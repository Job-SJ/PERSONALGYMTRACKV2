import logging


class SanitizedLogFilter(logging.Filter):
    def filter(self, record):
        # Exception messages and request paths can contain recovery links or secrets.
        record.msg = "Django request event (status %s)."
        record.args = (getattr(record, "status_code", "unknown"),)
        record.exc_info = None
        record.exc_text = None
        record.stack_info = None
        return True
