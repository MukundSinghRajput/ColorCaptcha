# Welcome CAPTCHA Bot

A Telegram group bot that challenges new members with color buttons.

When a user joins, the bot:

1. Temporarily restricts the user from sending messages.
2. Sends a CAPTCHA asking them to tap the named color.
3. Gives them 15 seconds to answer.
4. Restores their permissions on the correct tap.
5. Bans them if the timer expires.

## Setup

Create a bot with BotFather, then add it to your group or supergroup as an administrator.

The bot needs these administrator rights:

- Ban users
- Restrict members
- Delete messages, optional but recommended

Run it with:

```bash
BOT_TOKEN="123456:your-token" python main.py
```

If you use `uv`:

```bash
BOT_TOKEN="123456:your-token" uv run main.py
```

## Notes

- This uses long polling via `getUpdates`, so do not set a webhook for the same bot token.
- Active CAPTCHA state is kept in memory. Restarting the process clears pending challenges.
- Telegram inline buttons only support three colored styles: `danger`, `success`, and `primary`.
- Button labels and callback payloads do not contain the color answer; the mapping is kept in memory.
