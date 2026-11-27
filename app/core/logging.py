import logging
import re

SENSITIVE_PATTERNS = [
    (re.compile(r'("password"\s*:\s*)"[^"]*"', re.I), r'\1"***"'),
    (re.compile(r'("token"\s*:\s*)"[^"]*"', re.I), r'\1"***"'),
    (re.compile(r'("aadhaar"\s*:\s*)"[^"]*"', re.I), r'\1"***"'),
]


class RedactingFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        msg = super().format(record)
        for pattern, repl in SENSITIVE_PATTERNS:
            msg = pattern.sub(repl, msg)
        return msg


def configure_logging(level: int = logging.INFO) -> logging.Logger:
    logger = logging.getLogger("manpower_erp")
    if not logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(
            RedactingFormatter("%(asctime)s | %(levelname)s | %(name)s | %(message)s")
        )
        logger.addHandler(handler)
    logger.setLevel(level)
    return logger
