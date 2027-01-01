"""Small command-line client for the documents API (a dev tool until the web pages exist).

It logs in like the browser does (cookies + CSRF header) and calls the real API, so it
tests the same path the web app will use. The password is asked for (never printed) or
read from ASKDESK_PASSWORD. With 2FA on (staff and admins), the 6-digit code (or a backup
code) is asked for with getpass and never printed. The only thing saved to disk is the
random device id (ASKDESK_DEVICE_FILE, default ~/.askdesk/device_id), so repeated runs count
as one known device (no new-login email each time). It logs out when done, so a run never
takes one of your 3 device places (SPEC A13).

Run it inside Docker while `docker compose up` is running, e.g.:
    docker compose run --rm -v "${PWD}/private/samples:/samples:ro" api \
        python scripts/docs_client.py --email you@example.com upload /samples --date 2025-07-01

Commands: list | upload PATH... | wait ID | show ID | chunks ID | set-date ID DATE |
          confirm-personal-data ID... | publish ID... | replace ID FILE | unpublish ID |
          reprocess ID | delete ID      (ID... = one or more ids, done with one login)
"""

import argparse
import contextlib
import getpass
import os
import sys
import time
from collections.abc import Callable
from pathlib import Path

import httpx

MIME = {
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}
SESSION_COOKIES = ("access_token", "csrf_token")
REFRESH_COOKIE = "refresh_token"
DEVICE_COOKIE = "device_id"
PENDING_COOKIE = "twofa_pending"
CODE_PROMPT = "2FA code (6 digits, or a backup code): "


def _set_cookies(response: httpx.Response) -> dict[str, str]:
    """Cookie values the response sets (deleted cookies, with empty values, are skipped)."""
    found = {}
    for header in response.headers.get_list("set-cookie"):
        name, _, rest = header.partition("=")
        value = rest.split(";", 1)[0].strip('"')
        if value:
            found[name] = value
    return found


def default_device_file() -> Path:
    return Path(os.environ.get("ASKDESK_DEVICE_FILE") or Path.home() / ".askdesk" / "device_id")


def load_device_id(path: Path) -> str | None:
    try:
        value = path.read_text(encoding="ascii").strip()
    except (OSError, UnicodeDecodeError):
        return None
    return (
        value
        if 20 <= len(value) <= 100 and value.replace("-", "").replace("_", "").isalnum()
        else None
    )


def save_device_id(path: Path, value: str) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(value, encoding="ascii")
        path.chmod(0o600)
    except OSError:
        pass  # only a convenience: the next run is then a "new device" again


class ApiError(Exception):
    pass


class DocsClient:
    def __init__(self, http: httpx.Client, device_id: str | None = None) -> None:
        self.http = http
        self.cookies: dict[str, str] = {DEVICE_COOKIE: device_id} if device_id else {}
        self._refresh_token: str | None = None  # sent only with the final logout

    def _headers(self) -> dict[str, str]:
        # Cookies are sent by hand: the API marks them Secure, and inside Docker the API is
        # plain http://api:8000, where a normal cookie jar would refuse to send them.
        headers = {"Cookie": "; ".join(f"{k}={v}" for k, v in self.cookies.items())}
        if "csrf_token" in self.cookies:
            headers["X-CSRF-Token"] = self.cookies["csrf_token"]
        return headers

    def _call(self, method: str, path: str, **kw) -> httpx.Response:
        response = self.http.request(method, path, headers=self._headers(), **kw)
        if response.status_code >= 400:
            try:
                error = response.json()["error"]
                message = f"{error['code']}: {error['message']}"
            except (ValueError, KeyError, TypeError):
                message = response.text[:200]
            raise ApiError(f"HTTP {response.status_code} {message}")
        return response

    def login(
        self,
        workspace: str,
        email: str,
        password: str,
        ask_code: Callable[[], str] | None = None,
    ) -> None:
        """Password, then (with 2FA on) the code from `ask_code` (default: getpass)."""
        response = self._call(
            "POST", f"/w/{workspace}/auth/login", json={"email": email, "password": password}
        )
        got = _set_cookies(response)
        if response.json().get("two_factor_required"):
            if PENDING_COOKIE not in got:
                raise ApiError("login asked for a 2FA code but gave no pending cookie")
            code = (ask_code or (lambda: getpass.getpass(CODE_PROMPT)))().strip()
            self.cookies[PENDING_COOKIE] = got[PENDING_COOKIE]
            try:
                response = self._call("POST", "/auth/2fa/verify", json={"code": code})
            finally:
                self.cookies.pop(PENDING_COOKIE, None)
            got = _set_cookies(response)
        for name in (*SESSION_COOKIES, DEVICE_COOKIE):
            if name in got:
                self.cookies[name] = got[name]
        self._refresh_token = got.get(REFRESH_COOKIE)
        if not all(name in self.cookies for name in SESSION_COOKIES):
            raise ApiError("login did not return session cookies")

    def logout(self) -> None:
        """End this session (it frees its place in the 3-device limit). Errors are ignored."""
        if not self._refresh_token:
            return
        self.cookies[REFRESH_COOKIE] = self._refresh_token
        with contextlib.suppress(ApiError, httpx.HTTPError):
            self._call("POST", "/auth/logout")
        for name in (*SESSION_COOKIES, REFRESH_COOKIE):
            self.cookies.pop(name, None)
        self._refresh_token = None

    @property
    def device_id(self) -> str | None:
        return self.cookies.get(DEVICE_COOKIE)

    def list_documents(self) -> list[dict]:
        return self._call("GET", "/documents", params={"limit": 200}).json()

    def show(self, doc_id: str) -> dict:
        return self._call("GET", f"/documents/{doc_id}").json()

    def chunks(self, doc_id: str, limit: int) -> list[dict]:
        return self._call("GET", f"/documents/{doc_id}/chunks", params={"limit": limit}).json()

    def upload(self, path: Path, *, path_url: str = "/documents", **form: str | None) -> dict:
        mime = MIME.get(path.suffix.lower(), "application/octet-stream")
        data = {k: v for k, v in form.items() if v}
        files = {"file": (path.name, path.read_bytes(), mime)}
        return self._call("POST", path_url, files=files, data=data).json()

    def patch(self, doc_id: str, body: dict) -> dict:
        return self._call("PATCH", f"/documents/{doc_id}", json=body).json()

    def delete(self, doc_id: str) -> None:
        self._call("DELETE", f"/documents/{doc_id}")

    def action(self, doc_id: str, name: str) -> dict:
        return self._call("POST", f"/documents/{doc_id}/{name}").json()


def row(doc: dict) -> str:
    reason = f"  ({doc['failure_reason']})" if doc.get("failure_reason") else ""
    pii = ""
    if doc.get("personal_data"):
        confirmed = doc.get("personal_data_confirmed_at")
        pii = "  [personal data confirmed]" if confirmed else "  [personal data found]"
    return (
        f"{doc['id']}  v{doc['version']}  {doc['status']:<11} {doc['doc_date'] or '----------'}  "
        f"{doc['title']}{pii}{reason}"
    )


def files_in(paths: list[str]) -> list[Path]:
    found: list[Path] = []
    for raw in paths:
        p = Path(raw)
        if p.is_dir():
            found += sorted(x for x in p.iterdir() if x.suffix.lower() in MIME)
        else:
            found.append(p)
    return found


def wait(client: DocsClient, doc_id: str, timeout: float = 600) -> dict:
    end = time.monotonic() + timeout
    while True:
        doc = client.show(doc_id)
        if doc["status"] != "processing" or time.monotonic() > end:
            return doc
        time.sleep(3)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    p.add_argument("--api", default=os.environ.get("ASKDESK_API", "http://api:8000"))
    p.add_argument("--workspace", default=os.environ.get("ASKDESK_WORKSPACE", "cse"))
    p.add_argument("--email", default=os.environ.get("ASKDESK_EMAIL"))
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("list")
    up = sub.add_parser("upload", help="upload files, or every PDF/DOCX in a folder")
    up.add_argument("paths", nargs="+")
    up.add_argument("--date", help="YYYY-MM-DD (needed later to publish)")
    up.add_argument("--visibility", choices=["everyone", "staff"])
    up.add_argument("--title", help="only when uploading one file")
    for name in ("show", "wait", "unpublish", "reprocess"):
        sub.add_parser(name).add_argument("id")
    sub.add_parser("delete", help="delete a document and its file (audited)").add_argument("id")
    for name in ("confirm-personal-data", "publish"):
        sub.add_parser(name).add_argument("ids", nargs="+", metavar="ID")
    ch = sub.add_parser("chunks")
    ch.add_argument("id")
    ch.add_argument("--limit", type=int, default=5)
    sd = sub.add_parser("set-date")
    sd.add_argument("id")
    sd.add_argument("date")
    rp = sub.add_parser("replace", help="upload a revised file as the next version")
    rp.add_argument("id")
    rp.add_argument("path")
    rp.add_argument("--date", help="YYYY-MM-DD of the revised document")
    return p


def run(args: argparse.Namespace, client: DocsClient) -> None:
    cmd = args.command
    if cmd == "list":
        for doc in client.list_documents():
            print(row(doc))
    elif cmd == "upload":
        files = files_in(args.paths)
        if not files:
            raise ApiError("no PDF or DOCX files found")
        for path in files:
            try:
                doc = client.upload(
                    path,
                    title=args.title if len(files) == 1 else None,
                    doc_date=args.date,
                    visibility=args.visibility,
                )
                print("uploaded  " + row(doc))
            except ApiError as exc:
                print(f"REFUSED   {path.name}: {exc}")
        print("Processing runs in the background. Check with:  list   (or  wait ID)")
    elif cmd == "replace":
        doc = client.upload(
            Path(args.path), path_url=f"/documents/{args.id}/versions", doc_date=args.date
        )
        print("new version  " + row(doc))
    elif cmd == "wait":
        print(row(wait(client, args.id)))
    elif cmd == "show":
        doc = client.show(args.id)
        print(row(doc))
        print(f"  pages={doc['page_count']}  chunks={doc['chunk_count']}", end="")
        print(f"  file={doc['original_filename']}")
        if doc.get("personal_data"):
            print(f"  personal data: {doc['personal_data']}")
    elif cmd == "chunks":
        for c in client.chunks(args.id, args.limit):
            header = c["embed_text"].split("\n", 1)[0]
            ocr = "  OCR" if c.get("is_ocr") else ""
            print(
                f"--- #{c['chunk_index']}  page={c['page']}  tokens={c['token_count']}{ocr}", end=""
            )
            print(f"  [{header}]")
            print(c["content"][:400])
    elif cmd == "delete":
        doc = client.show(args.id)
        client.delete(args.id)
        print("deleted   " + row(doc))
    elif cmd == "set-date":
        print(row(client.patch(args.id, {"doc_date": args.date})))
    elif cmd in ("confirm-personal-data", "publish"):
        failed = 0
        for doc_id in args.ids:
            try:
                print(row(client.action(doc_id, cmd)))
            except ApiError as exc:  # one refused document does not stop the others
                failed += 1
                print(f"REFUSED   {doc_id}: {exc}")
        if failed:
            raise ApiError(f"{failed} of {len(args.ids)} documents were refused")
    else:
        print(row(client.action(args.id, cmd)))


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if not args.email:
        print("Give --email (or set ASKDESK_EMAIL).", file=sys.stderr)
        return 2
    password = os.environ.get("ASKDESK_PASSWORD") or getpass.getpass("Password: ")
    device_file = default_device_file()
    known_device = load_device_id(device_file)
    with httpx.Client(base_url=args.api, timeout=120) as http:
        client = DocsClient(http, device_id=known_device)
        try:
            client.login(args.workspace, args.email, password)
            if client.device_id and client.device_id != known_device:
                save_device_id(device_file, client.device_id)
            run(args, client)
        except ApiError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1
        except httpx.TransportError as exc:
            print(
                f"Error: cannot reach the API at {args.api} ({exc}). Is it running?",
                file=sys.stderr,
            )
            return 1
        finally:
            client.logout()
    return 0


if __name__ == "__main__":
    sys.exit(main())
