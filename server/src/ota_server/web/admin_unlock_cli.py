"""ota-admin-unlock: write the break-glass file that clears a login lock (decision D6)."""

from .unlock import create_unlock


def main() -> int:
    path = create_unlock()
    print(f"Unlock file written to {path}. The next login attempt clears the lock.")
    return 0
