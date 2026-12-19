"""Panel address for tests: HERA_BIND (default 127.0.0.1:8787), the same variable the server reads."""
import os

_bind = os.environ.get('HERA_BIND') or '127.0.0.1:8787'
HOST, _, _port = _bind.rpartition(':')
HOST = HOST.strip('[]')
PORT = int(_port)
ORIGIN = f"http://{HOST if ':' not in HOST else '[' + HOST + ']'}:{PORT}"
