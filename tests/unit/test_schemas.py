import pytest
from pydantic import ValidationError

from backend.app.schemas import (
    ALLOWED_ATTACHMENT_TYPES,
    MAX_ATTACHMENTS_PER_HOMEWORK,
    AttachmentCreate,
    HomeworkConfirmRequest,
)


def test_attachment_contract_constants() -> None:
    # Константа выводится из Literal схемы, поэтому разъехаться не может,
    # но сам набор закреплён: расширение типов — осознанная правка.
    assert ALLOWED_ATTACHMENT_TYPES == {"photo", "document"}
    assert MAX_ATTACHMENTS_PER_HOMEWORK == 5


def test_attachment_create_strips_file_id() -> None:
    attachment = AttachmentCreate(
        telegram_file_id="  AgAC-photo  ", file_type="photo"
    )

    assert attachment.telegram_file_id == "AgAC-photo"


@pytest.mark.parametrize("file_id", ["", "   "])
def test_attachment_create_rejects_blank_file_id(file_id: str) -> None:
    with pytest.raises(ValidationError):
        AttachmentCreate(telegram_file_id=file_id, file_type="photo")


def test_attachment_create_rejects_unknown_type() -> None:
    with pytest.raises(ValidationError):
        AttachmentCreate(telegram_file_id="file-id", file_type="audio")


def _confirm_body(attachments: list[dict]) -> dict:
    return {
        "telegram_user_id": 1,
        "raw_text": "математика стр 5",
        "subject": "Математика",
        "description": "Стр. 5",
        "deadline": None,
        "attachments": attachments,
    }


def test_confirm_request_rejects_more_than_max_attachments() -> None:
    too_many = [
        {"telegram_file_id": f"file-{index}", "file_type": "photo"}
        for index in range(MAX_ATTACHMENTS_PER_HOMEWORK + 1)
    ]

    with pytest.raises(ValidationError):
        HomeworkConfirmRequest.model_validate(_confirm_body(too_many))


def test_confirm_request_allows_max_attachments_and_defaults_to_empty() -> None:
    exactly_max = [
        {"telegram_file_id": f"file-{index}", "file_type": "photo"}
        for index in range(MAX_ATTACHMENTS_PER_HOMEWORK)
    ]

    assert (
        len(
            HomeworkConfirmRequest.model_validate(
                _confirm_body(exactly_max)
            ).attachments
        )
        == MAX_ATTACHMENTS_PER_HOMEWORK
    )

    body = _confirm_body([])
    del body["attachments"]
    assert HomeworkConfirmRequest.model_validate(body).attachments == []
