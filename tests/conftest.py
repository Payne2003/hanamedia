"""Chạy test không được đụng dữ liệu thật: AppServer quét / dời / ghi file trong ~/HanaMedia và thư mục kỹ năng của ~.
Chỉ đổi hai hàm tìm thư mục đó; không đổi USERPROFILE vì Chrome thật trong test sẽ không mở được."""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from runner import agent_cli, claude_bridge  # noqa: E402

_HOME = tempfile.TemporaryDirectory(prefix="hana-test-home-", ignore_cleanup_errors=True)
claude_bridge.default_folder = lambda: Path(_HOME.name) / "HanaMedia"
agent_cli._home = lambda: Path(_HOME.name)
