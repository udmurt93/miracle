from __future__ import annotations

import io
from datetime import date

import qrcode
from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy.orm import Session

from backend.app import crud
from backend.app.auth import (
    BearerIdentity,
    UserIdentity,
    resolve_user_identity,
)
from backend.app.db import get_db
from backend.app.invites import build_invite_link, build_vk_invite_link
from backend.app.models import Group, User
from backend.app.routers.auth import normalize_profile_name, normalize_username
from backend.app.schemas import (
    CreateGroupRequest,
    GroupStatusOut,
    JoinGroupRequest,
    LeaveGroupRequest,
    MemberOut,
    RegisterUserRequest,
    RegenerateInviteCodeRequest,
    RemoveMemberRequest,
    SetMemberPermissionRequest,
    SetPolicyRequest,
    TransferOwnerRequest,
    UserOut,
    UserProfileOut,
    UserProfileUpdateRequest,
)

router = APIRouter(tags=["groups"])


def _get_user_or_404(session: Session, identity: UserIdentity) -> User:
    user = crud.find_user_by_identity(session, identity)
    if user is None:
        raise HTTPException(status_code=404, detail="User not found")
    return user


def _require_owner(session: Session, requester: User) -> Group:
    """Вернуть группу, владельцем которой является requester, иначе 403."""
    if requester.group_id is None:
        raise HTTPException(status_code=403, detail="Requester is not in a group")

    group = session.get(Group, requester.group_id)
    if group is None:
        raise HTTPException(status_code=403, detail="Requester is not in a group")
    if group.owner_user_id != requester.id:
        raise HTTPException(
            status_code=403, detail="Only the group owner can do this"
        )
    return group


def _to_group_status(session: Session, user: User, group: Group) -> GroupStatusOut:
    """Собрать статус группы глазами пользователя для ответа API."""
    # Чётность идущей недели считает бэкенд, а не клиенты: правило якоря
    # (parity_anchor — понедельник НЕЧЁТНОЙ недели) должно жить в одном месте.
    # В режиме "weekly" чётности в модели нет, поэтому None.
    is_biweekly = (
        group.schedule_mode == crud.SCHEDULE_MODE_BIWEEKLY
        and group.parity_anchor is not None
    )
    return GroupStatusOut(
        id=group.id,
        name=group.name,
        invite_code=group.invite_code,
        invite_link=build_invite_link(group.invite_code),
        vk_invite_link=build_vk_invite_link(group.invite_code),
        posting_policy=group.posting_policy,
        is_owner=user.id == group.owner_user_id,
        can_post=crud.user_can_post(session, user),
        schedule_mode=group.schedule_mode,
        current_week_parity=(
            crud.get_week_parity(date.today(), group.parity_anchor)
            if is_biweekly
            else None
        ),
        # Флаги считаются для конкретного пользователя: общее расписание —
        # свойство группы, личное — свойство участника в этой группе.
        has_group_schedule=crud.has_group_schedule(session, group.id),
        has_personal_schedule=crud.has_personal_schedule(session, group.id, user.id),
    )


def _qr_png(data: str) -> bytes:
    """PNG QR-кода: чёрные модули на белом фоне, с полями по краям."""
    qr = qrcode.QRCode(box_size=8, border=2)
    qr.add_data(data)
    qr.make(fit=True)
    image = qr.make_image(fill_color="black", back_color="white")
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


@router.post("/groups", response_model=GroupStatusOut)
def create_group_endpoint(
    payload: CreateGroupRequest,
    session: Session = Depends(get_db),
    bearer: BearerIdentity = None,
) -> GroupStatusOut:
    identity = resolve_user_identity(
        payload.telegram_user_id, payload.vk_user_id, bearer
    )

    existing = crud.find_user_by_identity(session, identity)
    if existing is not None and existing.group_id is not None:
        current_group = session.get(Group, existing.group_id)
        code = current_group.invite_code if current_group is not None else "?"
        raise HTTPException(
            status_code=409,
            detail=(
                f"Вы уже состоите в группе {code}, сначала покиньте её"
            ),
        )

    group, owner = crud.create_group(
        session,
        identity.telegram_user_id,
        payload.full_name,
        owner_vk_user_id=identity.vk_user_id,
        name=payload.name,
    )
    session.commit()
    session.refresh(group)
    session.refresh(owner)
    return _to_group_status(session, owner, group)


@router.post("/groups/join", response_model=GroupStatusOut)
def join_group_endpoint(
    payload: JoinGroupRequest,
    session: Session = Depends(get_db),
    bearer: BearerIdentity = None,
) -> GroupStatusOut:
    identity = resolve_user_identity(
        payload.telegram_user_id, payload.vk_user_id, bearer
    )

    group = crud.join_group_by_code(
        session,
        payload.invite_code,
        identity.telegram_user_id,
        payload.full_name,
        vk_user_id=identity.vk_user_id,
    )
    if group is None:
        raise HTTPException(
            status_code=404, detail=f"Invite code {payload.invite_code!r} not found"
        )
    session.commit()
    session.refresh(group)
    user = _get_user_or_404(session, identity)
    return _to_group_status(session, user, group)


@router.get("/groups/me", response_model=GroupStatusOut)
def get_my_group_endpoint(
    telegram_user_id: int | None = None,
    vk_user_id: int | None = None,
    session: Session = Depends(get_db),
    bearer: BearerIdentity = None,
) -> GroupStatusOut:
    identity = resolve_user_identity(telegram_user_id, vk_user_id, bearer)
    user = _get_user_or_404(session, identity)
    if user.group_id is None:
        raise HTTPException(status_code=404, detail="User is not in a group")

    group = session.get(Group, user.group_id)
    if group is None:
        raise HTTPException(status_code=404, detail="User is not in a group")
    return _to_group_status(session, user, group)


@router.get("/groups/me/qr")
def get_my_group_qr_endpoint(
    telegram_user_id: int | None = None,
    vk_user_id: int | None = None,
    session: Session = Depends(get_db),
    bearer: BearerIdentity = None,
) -> Response:
    """PNG QR-кода со ссылкой-приглашением в группу запрашивающего.

    Работает и с Bearer Mini App, и с legacy `?telegram_user_id=`. Юзер без
    группы неотличим от несуществующего — 404 в обоих случаях.
    """
    identity = resolve_user_identity(telegram_user_id, vk_user_id, bearer)
    user = _get_user_or_404(session, identity)
    if user.group_id is None:
        raise HTTPException(status_code=404, detail="User is not in a group")

    group = session.get(Group, user.group_id)
    if group is None:
        raise HTTPException(status_code=404, detail="User is not in a group")

    return Response(
        content=_qr_png(build_invite_link(group.invite_code)),
        media_type="image/png",
    )


@router.post("/groups/leave")
def leave_group_endpoint(
    payload: LeaveGroupRequest,
    session: Session = Depends(get_db),
    bearer: BearerIdentity = None,
) -> dict[str, bool]:
    identity = resolve_user_identity(
        payload.telegram_user_id, payload.vk_user_id, bearer
    )
    left = crud.leave_group(
        session,
        identity.telegram_user_id,
        vk_user_id=identity.vk_user_id,
    )
    if not left:
        raise HTTPException(
            status_code=404, detail="User not found or not in a group"
        )
    session.commit()
    return {"left": True}


@router.post("/groups/invite-code/regenerate", response_model=GroupStatusOut)
def regenerate_invite_code_endpoint(
    payload: RegenerateInviteCodeRequest,
    session: Session = Depends(get_db),
    bearer: BearerIdentity = None,
) -> GroupStatusOut:
    """Владелец меняет инвайт-код: старый код сразу перестаёт работать."""
    identity = resolve_user_identity(
        payload.telegram_user_id, payload.vk_user_id, bearer
    )
    user = _get_user_or_404(session, identity)
    if user.group_id is None:
        raise HTTPException(status_code=404, detail="User is not in a group")

    group = session.get(Group, user.group_id)
    if group is None:
        raise HTTPException(status_code=404, detail="User is not in a group")
    if group.owner_user_id != user.id:
        raise HTTPException(
            status_code=403,
            detail="Only the group owner can regenerate the invite code",
        )

    crud.regenerate_invite_code(session, group)
    session.commit()
    session.refresh(group)
    return _to_group_status(session, user, group)


@router.get("/groups/members", response_model=list[MemberOut])
def list_group_members_endpoint(
    telegram_user_id: int | None = None,
    vk_user_id: int | None = None,
    session: Session = Depends(get_db),
    bearer: BearerIdentity = None,
) -> list[MemberOut]:
    """Состав группы: виден любому участнику (Шаг 19).

    404 — если запросившего нет в базе или он не состоит в группе.
    Менять права по-прежнему может только владелец (`/groups/members/permission`
    и `/groups/policy`), а читать состав нужно всем: объединённый экран
    «👥 Группа» в боте показывает участников и обычным участникам.
    """
    identity = resolve_user_identity(telegram_user_id, vk_user_id, bearer)
    requester = _get_user_or_404(session, identity)
    if requester.group_id is None:
        raise HTTPException(status_code=404, detail="User is not in a group")

    group = session.get(Group, requester.group_id)
    if group is None:
        raise HTTPException(status_code=404, detail="User is not in a group")
    return [
        MemberOut(
            telegram_user_id=member.telegram_user_id,
            vk_user_id=member.vk_user_id,
            full_name=member.full_name,
            first_name=member.first_name,
            username=member.username,
            is_owner=member.id == group.owner_user_id,
            # Фактическое право: владелец публикует всегда (см. crud.user_can_post).
            can_post=member.can_post or member.id == group.owner_user_id,
        )
        for member in crud.list_group_members(session, group.id)
    ]


@router.post("/groups/members/permission")
def set_member_permission_endpoint(
    payload: SetMemberPermissionRequest,
    session: Session = Depends(get_db),
    bearer: BearerIdentity = None,
) -> dict[str, bool]:
    requester_identity = resolve_user_identity(
        payload.requester_telegram_user_id,
        payload.requester_vk_user_id,
        bearer,
    )
    requester = _get_user_or_404(session, requester_identity)
    group = _require_owner(session, requester)

    if (
        payload.target_telegram_user_id is None
        and payload.target_vk_user_id is None
    ):
        # Цель — не аутентификация запрашивающего, поэтому 422, а не 401.
        raise HTTPException(
            status_code=422,
            detail="target telegram_user_id or vk_user_id is required",
        )
    target_identity = resolve_user_identity(
        payload.target_telegram_user_id,
        payload.target_vk_user_id,
        None,
    )
    updated = crud.set_member_can_post(
        session,
        group.id,
        target_identity.telegram_user_id,
        payload.can_post,
        target_vk_user_id=target_identity.vk_user_id,
    )
    if not updated:
        raise HTTPException(
            status_code=404, detail="Target user is not a member of this group"
        )
    session.commit()
    return {"can_post": payload.can_post}


@router.post("/groups/policy")
def set_policy_endpoint(
    payload: SetPolicyRequest,
    session: Session = Depends(get_db),
    bearer: BearerIdentity = None,
) -> dict[str, str]:
    requester_identity = resolve_user_identity(
        payload.requester_telegram_user_id,
        payload.requester_vk_user_id,
        bearer,
    )
    requester = _get_user_or_404(session, requester_identity)
    group = _require_owner(session, requester)

    try:
        crud.set_posting_policy(session, group.id, payload.policy)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if payload.policy == crud.POSTING_POLICY_EVERYONE:
        crud.grant_can_post_to_all_members(session, group.id)
    else:
        # «Забрать права у всех» — массовое действие, а не только правило для
        # новых участников: флаги текущих участников тоже сбрасываются.
        crud.revoke_can_post_from_all_members(
            session, group.id, group.owner_user_id
        )

    session.commit()
    return {"posting_policy": payload.policy}


def _get_target_member(
    session: Session,
    group: Group,
    telegram_user_id: int | None,
    vk_user_id: int | None,
) -> User:
    """Участник группы по платформенному id: 404, если его нет в этой группе."""
    target = crud.find_user_by_identity(
        session,
        UserIdentity(telegram_user_id=telegram_user_id, vk_user_id=vk_user_id),
    )
    if target is None or target.group_id != group.id:
        raise HTTPException(status_code=404, detail="Member not found")
    return target


@router.post("/groups/members/remove")
def remove_member_endpoint(
    payload: RemoveMemberRequest,
    session: Session = Depends(get_db),
    bearer: BearerIdentity = None,
) -> dict[str, bool]:
    """Удалить участника из группы (только владелец).

    Владелец удаляет себя не здесь: для этого есть `/groups/leave`, где
    владение передаётся или группа удаляется. Удаление участника ведёт себя
    как его самостоятельный выход: личные задания и файлы уходят, групповые
    остаются, вернуться можно по инвайт-коду.
    """
    requester_identity = resolve_user_identity(
        payload.requester_telegram_user_id,
        payload.requester_vk_user_id,
        bearer,
    )
    requester = _get_user_or_404(session, requester_identity)
    group = _require_owner(session, requester)

    target = _get_target_member(
        session,
        group,
        payload.target_telegram_user_id,
        payload.target_vk_user_id,
    )
    if target.id == group.owner_user_id:
        raise HTTPException(
            status_code=400,
            detail="The group owner cannot be removed",
        )

    crud.remove_group_member(session, group, target)
    session.commit()
    return {"removed": True}


@router.post("/groups/owner")
def transfer_owner_endpoint(
    payload: TransferOwnerRequest,
    session: Session = Depends(get_db),
    bearer: BearerIdentity = None,
) -> dict[str, bool]:
    """Передать владение выбранному участнику группы (только владелец).

    Старый владелец становится обычным участником и теряет флаг публикации;
    новый владелец получает полные права автоматически.
    """
    requester_identity = resolve_user_identity(
        payload.requester_telegram_user_id,
        payload.requester_vk_user_id,
        bearer,
    )
    requester = _get_user_or_404(session, requester_identity)
    group = _require_owner(session, requester)

    target = _get_target_member(
        session,
        group,
        payload.target_telegram_user_id,
        payload.target_vk_user_id,
    )
    if target.id == group.owner_user_id:
        raise HTTPException(
            status_code=400,
            detail="Member is already the group owner",
        )

    crud.transfer_group_owner(session, group, target)
    session.commit()
    return {"transferred": True}


@router.patch("/users/me", response_model=UserProfileOut)
def update_user_profile_endpoint(
    payload: UserProfileUpdateRequest,
    telegram_user_id: int | None = None,
    vk_user_id: int | None = None,
    session: Session = Depends(get_db),
    bearer: BearerIdentity = None,
) -> UserProfileOut:
    """Обновить имя и @username текущего пользователя.

    Работает и с Bearer Mini App, и с legacy-авторизацией бота. Обновляются
    только переданные поля (`model_fields_set`), явный null очищает значение.
    """
    identity = resolve_user_identity(telegram_user_id, vk_user_id, bearer)
    user = _get_user_or_404(session, identity)

    fields = payload.model_fields_set
    if "first_name" in fields:
        user.first_name = normalize_profile_name(payload.first_name, 150)
    if "username" in fields:
        user.username = normalize_username(payload.username)

    session.commit()
    session.refresh(user)
    return UserProfileOut(
        telegram_user_id=user.telegram_user_id,
        vk_user_id=user.vk_user_id,
        first_name=user.first_name,
        username=user.username,
    )


@router.post("/users/register", response_model=UserOut)
def register_user_endpoint(
    payload: RegisterUserRequest,
    session: Session = Depends(get_db),
    bearer: BearerIdentity = None,
) -> User:
    identity = resolve_user_identity(
        payload.telegram_user_id, payload.vk_user_id, bearer
    )
    user = crud.get_or_create_bare_user(
        session,
        identity.telegram_user_id,
        payload.full_name,
        vk_user_id=identity.vk_user_id,
    )
    session.commit()
    session.refresh(user)
    return user
