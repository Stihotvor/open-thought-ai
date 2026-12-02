"""ota-admin-hash: print an argon2id hash for OTA_ADMIN_PASSWORD_HASH (admin login rule 1)."""

import argparse
import getpass
import sys
from collections.abc import Sequence

from ota_server.web.auth_password import hash_password


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="ota-admin-hash",
        description="Prompt for the admin password twice and print its argon2id hash.",
    )
    parser.parse_args(argv)
    first = getpass.getpass("Admin password: ")
    second = getpass.getpass("Repeat password: ")
    if first != second:
        print("The passwords do not match.", file=sys.stderr)
        sys.exit(1)
    if not first:
        print("The password must not be empty.", file=sys.stderr)
        sys.exit(1)
    print(hash_password(first))
    return 0


if __name__ == "__main__":
    sys.exit(main())
