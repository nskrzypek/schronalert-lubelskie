"""Interactive terminal client with human-in-the-loop approvals.

Usage:
    python -m schronalert.cli                       # Gemini (needs credentials)
    SCHRONALERT_MODEL_BACKEND=mock python -m schronalert.cli   # offline demo
"""

from __future__ import annotations

import asyncio
import sys

from .runtime import SchronAlertService

BANNER = """\
🛡️  SchronAlert – asystent Ochrony Ludności (woj. lubelskie)
   W sytuacji zagrożenia życia dzwoń natychmiast na 112.
   Dane o schronach są SYNTETYCZNE – weryfikuj na gdziesieukryc.pl.
   Wpisz 'exit', aby zakończyć.
"""


async def _main() -> None:
    service = SchronAlertService()
    user_id = "cli-user"
    session_id = await service.ensure_session(user_id)
    print(BANNER)
    try:
        while True:
            try:
                message = input("Ty> ").strip()
            except EOFError:
                break
            if message.lower() in {"exit", "quit", "koniec"}:
                break
            if not message:
                continue
            result = await service.chat(user_id, message, session_id)
            print(f"\nSchronAlert> {result.reply}\n")
            while result.pending_confirmations:
                pending = result.pending_confirmations[0]
                print(f"⚠️  Akcja wymaga zgody: {pending.tool_name} {pending.tool_args}")
                answer = input("Zatwierdzasz? [t/N]> ").strip().lower()
                result = await service.confirm(user_id, session_id, pending.confirmation_id, answer in {"t", "tak", "y", "yes"})
                print(f"\nSchronAlert> {result.reply}\n")
    finally:
        await service.shutdown()


def main() -> None:
    try:
        asyncio.run(_main())
    except KeyboardInterrupt:
        sys.exit(0)


if __name__ == "__main__":
    main()
