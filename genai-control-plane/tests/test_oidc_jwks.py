from __future__ import annotations

import json
import threading
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from services.common.identity import claims_to_oidc_fields, verify_oidc_jwt


def _jwks_and_key():
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public_key = private_key.public_key()
    jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(public_key))
    jwk["kid"] = "test-key"
    jwk["use"] = "sig"
    jwk["alg"] = "RS256"
    return private_key, {"keys": [jwk]}


class _JwksHandler(BaseHTTPRequestHandler):
    jwks: dict = {}

    def do_GET(self) -> None:  # noqa: N802
        body = json.dumps(self.jwks).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args) -> None:  # noqa: A003
        return


def _serve_jwks(jwks: dict) -> tuple[HTTPServer, str]:
    _JwksHandler.jwks = jwks
    server = HTTPServer(("127.0.0.1", 0), _JwksHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address
    return server, f"http://{host}:{port}/jwks"


def _token(private_key, **overrides) -> str:
    now = datetime.now(UTC)
    claims = {
        "sub": "erin@examplecorp.com",
        "iss": "https://idp.examplecorp.com",
        "aud": "genai-control-plane",
        "groups": ["Engineering"],
        "business_unit": "engineering",
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=5)).timestamp()),
    }
    claims.update(overrides)
    return jwt.encode(claims, private_key, algorithm="RS256", headers={"kid": "test-key"})


def test_jwks_verifies_valid_token_and_maps_claims() -> None:
    private_key, jwks = _jwks_and_key()
    server, url = _serve_jwks(jwks)
    try:
        claims = verify_oidc_jwt(
            _token(private_key),
            jwks_url=url,
            issuer="https://idp.examplecorp.com",
            audience="genai-control-plane",
        )
        subject, groups, business_unit = claims_to_oidc_fields(claims)
        assert subject == "erin@examplecorp.com"
        assert groups == ["Engineering"]
        assert business_unit == "engineering"
    finally:
        server.shutdown()


def test_jwks_rejects_expired_wrong_issuer_and_audience() -> None:
    private_key, jwks = _jwks_and_key()
    server, url = _serve_jwks(jwks)
    try:
        expired = _token(
            private_key,
            exp=int((datetime.now(UTC) - timedelta(minutes=1)).timestamp()),
        )
        cases = (
            (expired, "https://idp.examplecorp.com", "genai-control-plane"),
            (
                _token(private_key, iss="https://evil.example"),
                "https://idp.examplecorp.com",
                "genai-control-plane",
            ),
            (
                _token(private_key, aud="other-api"),
                "https://idp.examplecorp.com",
                "genai-control-plane",
            ),
        )
        for token, issuer, audience in cases:
            try:
                verify_oidc_jwt(token, jwks_url=url, issuer=issuer, audience=audience)
                raise AssertionError("expected JWT verification to fail")
            except PermissionError:
                pass
    finally:
        server.shutdown()
