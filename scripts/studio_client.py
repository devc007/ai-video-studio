"""Small HTTP client for the test scripts. It keeps cookies, as a browser does."""
import hashlib
import http.cookiejar
import json
import secrets
import urllib.error
import urllib.request


def solve(challenge: str, bits: int) -> str:
    """Find the proof-of-work answer that the sign-up needs."""
    n = 0
    while int.from_bytes(hashlib.sha256(f"{challenge}:{n}".encode()).digest(), "big") >> (256 - bits):
        n += 1
    return str(n)


class Client:
    def __init__(self, site: str, api: str = "/api", agent: str = "studio-test"):
        self.site, self.api, self.agent = site, api, agent
        self.jar = http.cookiejar.CookieJar()
        self.http = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))
        self.email = self.password = ""

    def raw(self, path, body=None, headers=None, method=None):
        """Returns (status, headers, text)."""
        data = None if body is None else body if isinstance(body, bytes) else json.dumps(body).encode()
        request = urllib.request.Request(self.site + path, data=data, method=method, headers={
            "Content-Type": "application/json", "User-Agent": self.agent, **(headers or {})})
        try:
            with self.http.open(request, timeout=15) as response:
                return response.status, response.headers, response.read().decode(errors="replace")
        except urllib.error.HTTPError as error:
            return error.code, error.headers, error.read().decode(errors="replace")

    def call(self, path, body=None, headers=None, method=None):
        """Returns (status, JSON or None)."""
        status, _, text = self.raw(self.api + path, body, headers, method)
        try:
            return status, json.loads(text) if text else None
        except ValueError:
            return status, None

    def signup(self, prefix="test"):
        self.email = f"{prefix}-{secrets.token_hex(6)}@example.test"
        self.password = secrets.token_hex(12)
        body = {"email": self.email, "password": self.password}
        status, challenge = self.call("/challenge")
        if status == 200:
            body |= {"challenge": challenge["challenge"],
                     "answer": solve(challenge["challenge"], challenge["bits"])}
        status, reply = self.call("/signup", body)
        if status != 201:
            raise RuntimeError(f"Sign-up failed: {status} {reply}")
        return self

    def generate(self, prompt="fictional product", **extra):
        return self.call("/generate", {"prompt": prompt, **extra},
                         {"Idempotency-Key": secrets.token_hex(16)})
