"""作者侧：按用户的机器码生成开通码。仅自己用，不打包进软件。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "app"))
import license as lic  # noqa: E402


def main() -> int:
    mid = sys.argv[1] if len(sys.argv) > 1 else input("机器码（例如 6F3A-2B9C-77D1-0A44）：")
    mid = mid.strip().upper()
    print("机器码:", mid)
    print("开通码:", lic.make_code(mid))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
