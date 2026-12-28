from link_brain import ai_health, problems, storage
from test_ai_health_1008 import configured  # noqa: F401


def test_cli_quota_and_recovery(configured):
    cfg = {"mode": "cli", "command": "demo run", "model": "wrong"}
    failure = {"code": "NEEDS_HUMAN.QUOTA_EXCEEDED"}
    ai_health.record("summaryAI", failure, item_id="first", cfg=cfg)
    ai_health.record("summaryAI", failure, item_id="second", cfg=cfg, switched_to="backup")
    row = problems.load(include_minor=False)[0]
    assert "demo" in row["reason"] and "wrong" not in row["reason"] and "充值" not in row["reason"]
    assert ai_health.affected("summaryAI") == ["first"]
    ai_health.record("summaryAI", failure, item_id="first", cfg=cfg, switched_to="backup")
    assert not problems.load(include_minor=False)
    assert ai_health.status()["summaryAI"]["items"] == 0


def test_retrying_comments():
    row = dict(step="comments.fill", code="TRANSIENT.STEP_CRASHED", reason="当前笔记暂时无法浏览")
    assert problems.is_minor(row)
    assert not problems.is_minor(dict(row, reason="ValueError"))
    assert problems.is_minor(dict(row, code="PERMANENT.COMMENTS_INCOMPLETE", reason="缺 8 条", action="retry_later"))


def test_deleted_video():
    row = dict(step="cli.videos", code="TRANSIENT.STEP_CRASHED",
               reason=r"FileNotFoundError: 'vault\\._archive\\xiaohongshu\\demo\\meta.json'")
    assert not problems.is_minor(row)
    folder = storage.trash_root() / "xiaohongshu" / "demo"
    folder.mkdir(parents=True)
    (folder / "restore.json").write_text("{}", encoding="utf8")
    assert problems.is_minor(row)
