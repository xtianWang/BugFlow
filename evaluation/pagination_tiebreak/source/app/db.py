import sqlite3
from contextlib import closing


def connect(path):
    return closing(sqlite3.connect(path))
