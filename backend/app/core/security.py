"""Security baseline constants and safe response headers.

IMPORTANT:
Authentication, password hashing, session/JWT verification, role-based access control (RBAC),
organization/branch tenant isolation enforcement, and audit logging are NOT implemented in Step 1.
Only transport/header baselines and secret-safe configuration handling exist here.
"""

from __future__ import annotations

SECURITY_HEADERS: dict[str, str] = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "Permissions-Policy": "geolocation=(), microphone=(), camera=()",
}
