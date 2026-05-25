from typing import List

try:
    from .models.schemas import SalesforceRequestResult
except ImportError:
    from models.schemas import SalesforceRequestResult

_ACTION_EMOJI = {
    "processed": ":white_check_mark:",
    "skipped": ":fast_forward:",
    "error": ":x:",
}

_ACTION_LABEL = {
    "processed": "Procesado",
    "skipped": "Omitido",
    "error": "Error",
}


def format_results_blocks(results: List[SalesforceRequestResult], title: str) -> List[dict]:
    processed = [result for result in results if result.action == "processed"]
    skipped = [result for result in results if result.action == "skipped"]
    errors = [result for result in results if result.action == "error"]

    blocks: List[dict] = [
        {
            "type": "header",
            "text": {
                "type": "plain_text",
                "text": "Resultados Salesforce",
                "emoji": True,
            },
        },
        {
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": (
                    f"*Flujo:* {title}\n"
                    f"*Total:* {len(results)}   "
                    f":white_check_mark: {len(processed)} procesados   "
                    f":fast_forward: {len(skipped)} omitidos   "
                    f":x: {len(errors)} errores"
                ),
            },
        },
        {"type": "divider"},
    ]

    for result in results:
        emoji = _ACTION_EMOJI.get(result.action, ":grey_question:")
        label = _ACTION_LABEL.get(result.action, result.action)

        blocks.append(
            {
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": (
                        f"{emoji} *[{label}]* {result.record_name} _({result.record_type})_\n"
                        f"<{result.url}|Ver registro>\n"
                        f"_{result.reason}_"
                    ),
                },
            }
        )

    return blocks


def format_error_block(message: str) -> List[dict]:
    return [
        {
            "type": "section",
            "text": {"type": "mrkdwn", "text": f":x: *Error:* {message}"},
        }
    ]
