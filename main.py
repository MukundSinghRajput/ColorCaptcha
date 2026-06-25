from __future__ import annotations

import html
import json
import logging
import os
import random
import secrets
import time
from dataclasses import dataclass
from typing import Any

import httpx


API_BASE = "https://api.telegram.org/bot{token}/{method}"
CAPTCHA_SECONDS = 15
POLL_TIMEOUT_SECONDS = 1
REQUEST_TIMEOUT_SECONDS = 5

COLORS = [
    ("Red", "danger"),
    ("Blue", "primary"),
    ("Green", "success"),
]

LOCKED_PERMISSIONS = {
    "can_send_messages": False,
    "can_send_audios": False,
    "can_send_documents": False,
    "can_send_photos": False,
    "can_send_videos": False,
    "can_send_video_notes": False,
    "can_send_voice_notes": False,
    "can_send_polls": False,
    "can_send_other_messages": False,
    "can_add_web_page_previews": False,
    "can_react_to_messages": False,
    "can_edit_tag": False,
    "can_change_info": False,
    "can_invite_users": False,
    "can_pin_messages": False,
    "can_manage_topics": False,
}

UNLOCKED_PERMISSIONS = {key: True for key in LOCKED_PERMISSIONS}


@dataclass
class Challenge:
    chat_id: int
    chat_name: str
    user_id: int
    message_id: int
    answer: str
    token: str
    button_answers: dict[str, str]
    expires_at: float


class TelegramError(RuntimeError):
    pass


class TelegramBot:
    def __init__(self, token: str) -> None:
        self.token = token
        self.client = httpx.Client()
        self.offset: int | None = None
        self.challenges_by_user: dict[tuple[int, int], Challenge] = {}
        self.challenges_by_token: dict[str, Challenge] = {}

    def run(self) -> None:
        logging.info("Welcome CAPTCHA bot started")
        while True:
            self.ban_expired_challenges()
            try:
                updates = self.api(
                    "getUpdates",
                    {
                        "offset": self.offset,
                        "timeout": POLL_TIMEOUT_SECONDS,
                        "allowed_updates": json.dumps(["message", "callback_query"]),
                    },
                )
            except TelegramError:
                logging.exception("Failed to fetch updates")
                time.sleep(3)
                continue

            for update in updates:
                self.offset = update["update_id"] + 1
                self.handle_update(update)

    def handle_update(self, update: dict[str, Any]) -> None:
        if "message" in update:
            self.handle_message(update["message"])
        elif "callback_query" in update:
            self.handle_callback(update["callback_query"])

    def handle_message(self, message: dict[str, Any]) -> None:
        chat = message.get("chat", {})
        chat_id = chat.get("id")
        if not isinstance(chat_id, int):
            return

        chat_name = self.chat_name(chat)
        for user in message.get("new_chat_members", []):
            if user.get("is_bot"):
                continue
            self.create_challenge(chat_id, chat_name, user)

    def create_challenge(self, chat_id: int, chat_name: str, user: dict[str, Any]) -> None:
        user_id = user["id"]
        self.remove_challenge(chat_id, user_id)

        colors = random.sample(COLORS, k=len(COLORS))
        answer, _style = random.choice(colors)
        token = secrets.token_hex(8)
        button_answers = {secrets.token_urlsafe(8): color.lower() for color, _style in colors}

        self.safe_call(
            "restrictChatMember",
            {
                "chat_id": chat_id,
                "user_id": user_id,
                "permissions": json.dumps(LOCKED_PERMISSIONS),
                "use_independent_chat_permissions": True,
            },
        )

        mention = self.user_mention(user)
        text = (
            f"Welcome {mention}.\n\n"
            f"Tap <b>{answer}</b> within {CAPTCHA_SECONDS} seconds to stay in the group."
        )
        reply_markup = {
            "inline_keyboard": [
                [
                    {
                        "text": "Tap",
                        "callback_data": f"captcha:{token}:{button_token}",
                        **({"style": style} if style else {}),
                    }
                    for (color, style), button_token in zip(colors, button_answers)
                ],
            ]
        }
        sent = self.api(
            "sendMessage",
            {
                "chat_id": chat_id,
                "text": text,
                "parse_mode": "HTML",
                "reply_markup": json.dumps(reply_markup),
            },
        )

        challenge = Challenge(
            chat_id=chat_id,
            chat_name=chat_name,
            user_id=user_id,
            message_id=sent["message_id"],
            answer=answer.lower(),
            token=token,
            button_answers=button_answers,
            expires_at=time.monotonic() + CAPTCHA_SECONDS,
        )
        self.challenges_by_user[(chat_id, user_id)] = challenge
        self.challenges_by_token[token] = challenge

    def handle_callback(self, callback: dict[str, Any]) -> None:
        callback_id = callback["id"]
        data = callback.get("data", "")
        sender = callback.get("from", {})

        parts = data.split(":", 2)
        if len(parts) != 3 or parts[0] != "captcha":
            return

        token, button_token = parts[1], parts[2]
        challenge = self.challenges_by_token.get(token)
        if challenge is None:
            self.safe_call(
                "answerCallbackQuery",
                {
                    "callback_query_id": callback_id,
                    "text": "This CAPTCHA has expired.",
                    "show_alert": True,
                },
            )
            return

        if sender.get("id") != challenge.user_id:
            self.safe_call(
                "answerCallbackQuery",
                {
                    "callback_query_id": callback_id,
                    "text": "This isn't meant for you.",
                    "show_alert": True,
                },
            )
            return

        if time.monotonic() > challenge.expires_at:
            self.safe_call(
                "answerCallbackQuery",
                {
                    "callback_query_id": callback_id,
                    "text": "Too late.",
                    "cache_time": 0,
                    "show_alert": True,
                },
            )
            self.ban_challenge(challenge)
            return

        picked_color = challenge.button_answers.get(button_token)
        if picked_color != challenge.answer:
            self.safe_call(
                "answerCallbackQuery",
                {
                    "callback_query_id": callback_id,
                    "text": "Wrong color. Try again before time runs out.",
                    "cache_time": 0,
                    "show_alert": True,
                },
            )
            return

        self.safe_call(
            "answerCallbackQuery",
            {"callback_query_id": callback_id, "text": "Verified.", "cache_time": 0},
        )
        self.safe_call(
            "restrictChatMember",
            {
                "chat_id": challenge.chat_id,
                "user_id": challenge.user_id,
                "permissions": json.dumps(UNLOCKED_PERMISSIONS),
                "use_independent_chat_permissions": True,
            },
        )
        self.safe_call(
            "editMessageReplyMarkup",
            {"chat_id": challenge.chat_id, "message_id": challenge.message_id},
        )
        self.safe_call(
            "deleteMessage",
            {"chat_id": challenge.chat_id, "message_id": challenge.message_id},
        )
        self.safe_call(
            "sendMessage",
            {
                "chat_id": challenge.chat_id,
                "text": f"Hello {self.user_mention(sender)} welcome to {html.escape(challenge.chat_name)}",
                "parse_mode": "HTML",
            },
        )
        self.remove_challenge(challenge.chat_id, challenge.user_id)

    def ban_expired_challenges(self) -> None:
        now = time.monotonic()
        for challenge in list(self.challenges_by_user.values()):
            if now >= challenge.expires_at:
                self.ban_challenge(challenge)

    def ban_challenge(self, challenge: Challenge) -> None:
        self.safe_call(
            "banChatMember",
            {
                "chat_id": challenge.chat_id,
                "user_id": challenge.user_id,
                "revoke_messages": True,
            },
        )
        self.safe_call(
            "editMessageReplyMarkup",
            {"chat_id": challenge.chat_id, "message_id": challenge.message_id},
        )
        self.remove_challenge(challenge.chat_id, challenge.user_id)

    def remove_challenge(self, chat_id: int, user_id: int) -> None:
        challenge = self.challenges_by_user.pop((chat_id, user_id), None)
        if challenge:
            self.challenges_by_token.pop(challenge.token, None)

    def user_mention(self, user: dict[str, Any]) -> str:
        first_name = html.escape(user.get("first_name") or "there")
        return f'<a href="tg://user?id={user["id"]}">{first_name}</a>'

    def chat_name(self, chat: dict[str, Any]) -> str:
        return str(chat.get("title") or chat.get("username") or chat.get("first_name") or "this chat")

    def safe_call(self, method: str, payload: dict[str, Any]) -> Any | None:
        try:
            return self.api(method, payload)
        except TelegramError:
            logging.exception("Telegram method failed: %s", method)
            return None

    def api(self, method: str, payload: dict[str, Any] | None = None) -> Any:
        payload = self.prepare_payload(payload or {})
        timeout = POLL_TIMEOUT_SECONDS + REQUEST_TIMEOUT_SECONDS
        if method != "getUpdates":
            timeout = REQUEST_TIMEOUT_SECONDS

        try:
            response = self.client.post(
                API_BASE.format(token=self.token, method=method),
                data=payload,
                timeout=timeout,
            )
            body = response.json()
        except (httpx.HTTPError, json.JSONDecodeError) as exc:
            raise TelegramError(str(exc)) from exc

        if not body.get("ok"):
            description = body.get("description", "Unknown Telegram API error")
            error_code = body.get("error_code", response.status_code)
            raise TelegramError(f"{error_code}: {description}")
        return body["result"]

    def prepare_payload(self, payload: dict[str, Any]) -> dict[str, Any]:
        prepared = {}
        for key, value in payload.items():
            if value is None:
                continue
            if isinstance(value, bool):
                prepared[key] = "true" if value else "false"
            else:
                prepared[key] = value
        return prepared


def main() -> None:
    logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
    token = os.getenv("BOT_TOKEN")
    if not token:
        raise SystemExit("Set BOT_TOKEN to your Telegram bot token.")

    TelegramBot(token).run()


if __name__ == "__main__":
    main()
