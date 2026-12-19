import hashlib
import time


def authenticate(c,key):
    row=c.execute("SELECT id FROM phones WHERE secret=? AND expires>?",
                  (hashlib.sha256(key.encode()).hexdigest(),time.time())).fetchone()
    if not row:
        raise PermissionError()
    return row[0]
