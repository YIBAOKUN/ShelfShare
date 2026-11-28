"""Password hashing for ShelfShare accounts (Python standard library only).

Passwords are never stored. The database keeps a salted PBKDF2-HMAC-SHA256 hash in the form
    pbkdf2_sha256$<iterations>$<salt hex>$<hash hex>
and a sign-in recomputes the hash with the stored salt and compares the two in constant time.
"""
import hashlib
import hmac
import os

ITERATIONS = 200_000


def hash_password(password, iterations=ITERATIONS):
    salt = os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return f"pbkdf2_sha256${iterations}${salt.hex()}${digest.hex()}"


def verify_password(password, stored):
    try:
        algorithm, iterations, salt_hex, digest_hex = (stored or "").split("$")
    except ValueError:
        return False
    if algorithm != "pbkdf2_sha256":
        return False
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), int(iterations))
    return hmac.compare_digest(digest.hex(), digest_hex)
