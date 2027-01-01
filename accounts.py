"""
허브 계정: 가입 코드로 회원가입, 아이디/비밀번호 로그인, 로그인 유지(세션).

- 가입 코드를 아는 사람만 계정을 만들 수 있다. 코드는 처음 실행할 때 자동으로 만들어진다.
- 계정 파일은 웹 서버가 공개하는 폴더 밖에 둔다: AVL_HUB_DATA_DIR (기본 ~/.avl-hub) / accounts.json, 권한 600
- 비밀번호는 scrypt 해시로, 세션 토큰은 SHA-256 으로만 저장한다.
- 브라우저에는 HttpOnly 쿠키로 저장된다. 쿠키는 포트를 가리지 않으므로 웹소켓(8765) 접속에도 같이 전송된다.

파이에서 직접 쓰는 명령 (서버가 켜져 있어도 됨):
    python3 accounts.py code            가입 코드 보기
    python3 accounts.py new-code        가입 코드 새로 만들기
    python3 accounts.py list            계정 목록
    python3 accounts.py passwd <아이디>  비밀번호 다시 정하기
"""
import contextlib
import fcntl
import getpass
import hashlib
import hmac
import json
import os
import re
import secrets
import sys
import tempfile
import threading
import time
import unicodedata
from http.cookies import CookieError, SimpleCookie

COOKIE_NAME = "avl_session"
COOKIE_MAX_AGE = 400 * 86400          # 브라우저 상한. 실제 만료는 아래 IDLE_SEC 로 서버가 판단
IDLE_SEC = 90 * 86400                 # 이 기간 동안 한 번도 안 쓰면 로그아웃
TOUCH_SEC = 86400                     # 마지막 사용 시각은 하루에 한 번만 파일에 기록

MAX_TRIES = 10                        # 같은 IP 에서 TRY_WINDOW_SEC 안에 허용하는 실패 횟수
TRY_WINDOW_SEC = 300

CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"   # 헷갈리는 0/O, 1/I/L 제외
MIN_PW = 8
MAX_PW = 128
ID_RE = re.compile(r"[\w.-]{2,32}")

SCRYPT = {"n": 2 ** 14, "r": 8, "p": 5}


class AuthError(Exception):
    """사용자에게 그대로 보여 줄 수 있는 오류"""

    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def data_dir():
    return os.environ.get("AVL_HUB_DATA_DIR") or os.path.join(os.path.expanduser("~"), ".avl-hub")


def normalize_id(value) -> str:
    return unicodedata.normalize("NFKC", str(value or "")).strip().lower()


def normalize_code(value) -> str:
    return re.sub(r"[^A-Z0-9]", "", unicodedata.normalize("NFKC", str(value or "")).upper())


def new_code() -> str:
    raw = "".join(secrets.choice(CODE_ALPHABET) for _ in range(8))
    return f"{raw[:4]}-{raw[4:]}"


def _pw_bytes(pw) -> bytes:
    return unicodedata.normalize("NFC", str(pw or "")).encode("utf-8", "replace")


# 해시 한 번에 16MB 를 쓰므로 동시에 여러 개 계산하지 않는다
_hash_lock = threading.Lock()


def hash_pw(pw) -> str:
    salt = secrets.token_bytes(16)
    with _hash_lock:
        digest = hashlib.scrypt(_pw_bytes(pw), salt=salt, **SCRYPT)
    return f"scrypt${SCRYPT['n']}${SCRYPT['r']}${SCRYPT['p']}${salt.hex()}${digest.hex()}"


def check_pw(pw, stored: str) -> bool:
    _, n, r, p, salt, digest = stored.split("$")
    with _hash_lock:
        got = hashlib.scrypt(_pw_bytes(pw), salt=bytes.fromhex(salt), n=int(n), r=int(r), p=int(p))
    return hmac.compare_digest(got.hex(), digest)


def _check_new_pw(pw):
    if not isinstance(pw, str) or not MIN_PW <= len(pw) <= MAX_PW:
        raise AuthError(f"Passwords must be {MIN_PW} to {MAX_PW} characters.")


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8", "replace")).hexdigest()


class AccountStore:
    """accounts.json 하나를 읽고 쓴다. 서버와 명령줄이 동시에 써도 되도록 파일 잠금을 건다."""

    def __init__(self, directory=None):
        self.dir = directory or data_dir()
        self.path = os.path.join(self.dir, "accounts.json")
        self._lock = threading.RLock()
        self._cache = None
        self._stamp = None
        self._tries = {}
        self._dummy_hash = None

    # ---------------------------------------------------------------- 파일
    def _read(self) -> dict:
        """파일이 바뀌었을 때만 다시 읽는다. 깨진 파일은 덮어쓰지 않고 오류로 알린다."""
        with self._lock:
            try:
                st = os.stat(self.path)
            except FileNotFoundError:
                self._cache = self._stamp = None
                return {"join_code": "", "users": {}, "sessions": {}}
            stamp = (st.st_ino, st.st_mtime_ns, st.st_size)
            if stamp != self._stamp:
                try:
                    with open(self.path, encoding="utf-8") as f:
                        data = json.load(f)
                    data["join_code"], data["users"], data["sessions"]
                except (ValueError, KeyError, TypeError) as e:
                    raise AuthError(f"The account file is damaged: {self.path}", 500) from e
                self._cache, self._stamp = data, stamp
            return self._cache

    @contextlib.contextmanager
    def _edit(self):
        """잠그고 최신 내용을 읽어 고친 뒤, 임시 파일로 써서 한 번에 바꿔치기"""
        with self._lock:
            os.makedirs(self.dir, mode=0o700, exist_ok=True)
            fd = os.open(self.path + ".lock", os.O_CREAT | os.O_RDWR, 0o600)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX)
                data = json.loads(json.dumps(self._read()))
                if not data["join_code"]:
                    data["join_code"] = new_code()
                yield data
                now = time.time()
                data["sessions"] = {k: s for k, s in data["sessions"].items()
                                    if s["user"] in data["users"] and now - s["used"] < IDLE_SEC}
                tmp_fd, tmp = tempfile.mkstemp(dir=self.dir, prefix=".accounts-")   # mkstemp 는 권한 600
                try:
                    with os.fdopen(tmp_fd, "w", encoding="utf-8") as f:
                        json.dump(data, f, ensure_ascii=False, indent=2)
                        f.flush()
                        os.fsync(f.fileno())
                    os.replace(tmp, self.path)
                except BaseException:
                    with contextlib.suppress(FileNotFoundError):
                        os.unlink(tmp)
                    raise
            finally:
                os.close(fd)

    # ---------------------------------------------------------------- 시도 횟수 제한
    def _begin_try(self, ip):
        """검사하기 전에 먼저 1회로 세고, 맞으면 _end_try 로 되돌린다 (동시에 몰아치는 시도도 막힘)"""
        now = time.time()
        with self._lock:
            self._tries = {k: recent for k, v in self._tries.items()
                           if (recent := [t for t in v if now - t < TRY_WINDOW_SEC])}
            tries = self._tries.setdefault(ip, [])
            if len(tries) >= MAX_TRIES:
                raise AuthError("Too many failed attempts. Try again in 5 minutes.", 429)
            tries.append(now)
        return now

    def _end_try(self, ip, stamp):
        with self._lock:
            with contextlib.suppress(ValueError):
                self._tries.get(ip, []).remove(stamp)

    # ---------------------------------------------------------------- 계정
    def has_users(self) -> bool:
        return bool(self._read()["users"])

    def join_code(self) -> str:
        code = self._read()["join_code"]
        if not code:
            with self._edit() as data:
                code = data["join_code"]
        return code

    def renew_code(self) -> str:
        with self._edit() as data:
            data["join_code"] = code = new_code()
        return code

    def members(self) -> list:
        return [{"id": uid, "created": u["created"]} for uid, u in self._read()["users"].items()]

    def signup(self, uid, pw, code, ip="") -> str:
        """계정을 만들고 바로 로그인. 세션 토큰 반환"""
        uid = normalize_id(uid)
        if not ID_RE.fullmatch(uid):
            raise AuthError("Usernames are 2–32 characters: letters, numbers and . _ - only.")
        _check_new_pw(pw)
        stamp = self._begin_try(ip)
        if not hmac.compare_digest(normalize_code(code), normalize_code(self.join_code())):
            raise AuthError("That join code isn't right.", 403)
        self._end_try(ip, stamp)
        pw_hash = hash_pw(pw)
        with self._edit() as data:
            # 해시를 계산하는 사이 코드가 바뀌었을 수 있어 저장 직전에 다시 확인
            if not hmac.compare_digest(normalize_code(code), normalize_code(data["join_code"])):
                raise AuthError("That join code isn't right.", 403)
            if uid in data["users"]:
                raise AuthError("That username is taken.", 409)
            data["users"][uid] = {"pw": pw_hash, "created": int(time.time())}
            return self._open_session(data, uid)

    def login(self, uid, pw, ip="") -> str:
        uid = normalize_id(uid)
        stamp = self._begin_try(ip)
        user = self._read()["users"].get(uid)
        if user is None and self._dummy_hash is None:
            self._dummy_hash = hash_pw(secrets.token_hex(8))
        # 없는 아이디여도 같은 시간이 걸리게 해서 아이디 존재 여부를 숨긴다
        pw_hash = user["pw"] if user else self._dummy_hash
        ok = len(str(pw or "")) <= MAX_PW and check_pw(pw, pw_hash)
        if not (ok and user):
            raise AuthError("Wrong username or password.", 401)
        self._end_try(ip, stamp)
        with self._edit() as data:
            if data["users"].get(uid, {}).get("pw") != pw_hash:
                raise AuthError("Wrong username or password.", 401)
            return self._open_session(data, uid)

    def set_password(self, uid, pw):
        uid = normalize_id(uid)
        _check_new_pw(pw)
        pw_hash = hash_pw(pw)
        with self._edit() as data:
            if uid not in data["users"]:
                raise AuthError("No such user.", 404)
            data["users"][uid]["pw"] = pw_hash
            data["sessions"] = {k: s for k, s in data["sessions"].items() if s["user"] != uid}

    def remove(self, uid, by):
        uid = normalize_id(uid)
        if uid == by:
            raise AuthError("You can't remove the account you're signed in with.")
        with self._edit() as data:
            if data["users"].pop(uid, None) is None:
                raise AuthError("No such user.", 404)

    # ---------------------------------------------------------------- 세션
    @staticmethod
    def _open_session(data, uid) -> str:
        token = secrets.token_urlsafe(32)
        data["sessions"][_token_hash(token)] = {"user": uid, "used": int(time.time())}
        return token

    def session_user(self, token):
        """유효한 세션이면 아이디, 아니면 None"""
        if not token:
            return None
        key, now = _token_hash(token), time.time()
        data = self._read()
        s = data["sessions"].get(key)
        if not s or s["user"] not in data["users"] or now - s["used"] >= IDLE_SEC:
            return None
        if now - s["used"] > TOUCH_SEC:
            with self._edit() as fresh:
                if key in fresh["sessions"]:
                    fresh["sessions"][key]["used"] = int(now)
        return s["user"]

    def logout(self, token):
        if token:
            with self._edit() as data:
                data["sessions"].pop(_token_hash(token), None)


def token_from_cookies(cookie_headers) -> str:
    """Cookie 헤더 값 목록에서 세션 토큰을 꺼낸다"""
    for raw in cookie_headers or []:
        for part in raw.split(";"):
            # 같은 주소의 다른 서비스가 심은 이상한 쿠키 때문에 전체가 실패하지 않도록 하나씩 읽는다
            try:
                jar = SimpleCookie(part.strip())
            except CookieError:
                continue
            if COOKIE_NAME in jar:
                return jar[COOKIE_NAME].value
    return ""


class AuthApiMixin:
    """http.server 핸들러에 POST /api/auth/* 를 붙인다. store 는 클래스 속성으로 지정."""

    store: AccountStore = None
    timeout = 30

    def do_POST(self):
        cookie = None
        try:
            # JSON 만 받는다: 다른 사이트의 <form> 으로는 이 형식을 보낼 수 없다
            if self.headers.get_content_type() != "application/json":
                raise AuthError("Bad request.", 415)
            try:
                size = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                size = -1
            if not 0 <= size <= 4096:
                raise AuthError("Bad request.", 413)
            try:
                body = json.loads(self.rfile.read(size) or b"{}")
            except ValueError:
                body = None
            if not isinstance(body, dict):
                raise AuthError("Bad request.")
            status, (reply, cookie) = 200, self._auth_api(self.path.split("?")[0], body)
        except AuthError as e:
            status, reply = e.status, {"error": str(e)}
        except OSError as e:
            print(f"[AUTH ERR] {e}", flush=True)
            status, reply = 500, {"error": "Couldn't read or write the account file. Check the hub log."}

        payload = json.dumps(reply, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        if cookie is not None:
            age = COOKIE_MAX_AGE if cookie else 0
            self.send_header("Set-Cookie", f"{COOKIE_NAME}={cookie}; Path=/; Max-Age={age}; HttpOnly; SameSite=Strict")
        self.end_headers()
        self.wfile.write(payload)

    def _auth_api(self, path, body):
        """(응답, 쿠키) 반환. 쿠키 None = 그대로, "" = 삭제"""
        store, ip = self.store, self.client_address[0]
        token = token_from_cookies(self.headers.get_all("Cookie"))

        if path == "/api/auth/state":
            return {"user": store.session_user(token), "has_users": store.has_users()}, None
        if path == "/api/auth/signup":
            session = store.signup(body.get("id"), body.get("pw"), body.get("code"), ip)
            print(f"[AUTH] 회원가입: {normalize_id(body.get('id'))} ({ip})", flush=True)
            return {"ok": True}, session
        if path == "/api/auth/login":
            return {"ok": True}, store.login(body.get("id"), body.get("pw"), ip)
        if path == "/api/auth/logout":
            store.logout(token)
            return {"ok": True}, ""

        # 여기부터는 로그인한 사람만
        user = store.session_user(token)
        if not user:
            raise AuthError("Please sign in.", 401)
        if path == "/api/auth/new-code":
            store.renew_code()
        elif path == "/api/auth/remove":
            store.remove(body.get("id"), by=user)
            print(f"[AUTH] 계정 삭제: {normalize_id(body.get('id'))} (by {user})", flush=True)
        elif path != "/api/auth/members":
            raise AuthError("Not found.", 404)
        return {"user": user, "code": store.join_code(), "members": store.members()}, None


def main(argv):
    store = AccountStore()
    cmd = argv[0] if argv else ""
    if cmd == "code":
        print(store.join_code())
    elif cmd == "new-code":
        print(store.renew_code())
    elif cmd == "list":
        for m in store.members():
            print(m["id"], time.strftime("%Y-%m-%d", time.localtime(m["created"])))
    elif cmd == "passwd" and len(argv) == 2:
        pw = getpass.getpass("새 비밀번호: ")
        if pw != getpass.getpass("한 번 더: "):
            raise AuthError("The passwords don't match.")
        store.set_password(argv[1], pw)
        print("바꿨어요. 이 계정으로 로그인한 기기는 모두 로그아웃됩니다.")
    else:
        print(__doc__)
        return 1
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except AuthError as err:
        sys.exit(f"[!] {err}")
