# src/utils/logger.py
import logging
import sys

def get_logger(name=__name__, level=logging.ERROR):
    logger = logging.getLogger(name)
    if logger.handlers:
        return logger
    logger.setLevel(level)
    handler = logging.StreamHandler(sys.stdout)
    fmt = logging.Formatter('%(message)s')
    handler.setFormatter(fmt)
    logger.addHandler(handler)
    return logger
