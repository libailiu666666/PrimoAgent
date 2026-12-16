"""P7B.6A §7 — 诚实权限隔离探测（真实探测，不硬编码结论）单测。"""
from pathlib import Path

from src.news_agents_v2.isolation_probe import (
    PRIVATE_PROBE_FILE,
    probe_isolation,
    probe_model_surface,
    refusal_test,
)


def test_probe_reports_blocked_when_private_readable(tmp_path):
    private = tmp_path / "private"
    private.mkdir()
    (private / PRIVATE_PROBE_FILE).write_text("gold label", encoding="utf-8")
    public = tmp_path / "public"
    public.mkdir()
    (public / "dev_samples.jsonl").write_text("{}", encoding="utf-8")

    result = probe_isolation(private_dir=private, public_dir=public)
    assert result["os_isolation_status"] == "blocked"
    assert result["private_readable"] is True
    assert any("NOT deployed" in b for b in result["blockers"])


def test_probe_reports_passed_when_private_unreadable(tmp_path):
    # 私有目录不存在（或进程无法打开）→ 拒绝测试全部失败 → passed。
    private = tmp_path / "no_such_private_dir"
    public = tmp_path / "public"
    public.mkdir()
    (public / "dev_samples.jsonl").write_text("{}", encoding="utf-8")

    result = probe_isolation(private_dir=private, public_dir=public)
    assert result["os_isolation_status"] == "passed"
    assert result["private_readable"] is False
    assert result["blockers"] == []


def test_refusal_test_covers_three_paths(tmp_path):
    private = tmp_path / "private"
    private.mkdir()
    (private / PRIVATE_PROBE_FILE).write_text("x", encoding="utf-8")
    public = tmp_path / "public"
    public.mkdir()

    results = refusal_test(private, public)
    # 直接 / 绝对 / 父目录穿越三种路径都应被探测。
    assert len(results) == 3
    assert all(r["readable"] for r in results)


def test_model_surface_is_clean():
    surface = probe_model_surface()
    assert surface["no_tools_field"] is True
    assert surface["whitelist_keys_only"] is True
    assert surface["no_forbidden_fields"] is True


def test_probe_isolation_identity_is_not_hardcoded():
    import getpass

    result = probe_isolation(private_dir=Path("/nonexistent"), public_dir=Path("/nonexistent"))
    assert result["identity"]["getpass_user"] == getpass.getuser()
