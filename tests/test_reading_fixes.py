from link_brain import agentmd, render
from link_brain.sources.xiaohongshu import comment_fill
from test_highlight_1008 import _setup


def test_position(tmp_path, monkeypatch):
    body = '<p data-p="0">这里重复，这里重复。</p><div class="lb-comment-text">这里重复</div>'
    path = _setup(tmp_path, monkeypatch, body)
    def change(n, **opts):
        return render.set_highlights("xhs-deadbeef01", ["这里重复"], occurrences=[n], **opts)
    assert change(1)["changed"]
    assert change(2, color="blue")["changed"]
    assert change(1, color="pink")["changed"]
    marked = path.read_text(encoding="utf8")
    assert '这里重复，<mark class="lb-hl-pink">这里重复</mark>' in marked
    assert render._restore_marks(body, marked) in marked
    assert change(1, remove=True)["changed"]
    assert render._restore_marks(body, path.read_text(encoding="utf8")) == body.replace(">这里重复</div>", '><mark class="lb-hl-blue">这里重复</mark></div>')


def test_own_reply_and_diagram():
    reply = {"author": {"user_id": "me"}, "text": "好"}
    chosen, _ = agentmd.select_comments([("c1", {"text": "怎么保存这段文字"}), ("c1.1", reply)],
        author_id="me", valuable=set(), noise=set(), with_text=set(), max_count=0, max_chars=0)
    assert "c1.1" in chosen
    assert "存疑" in agentmd.doubt_note({"status":"ok","refined":{"status":"ok","kind":"diagram"}}, "图")
    assert agentmd.public_links("https://example.org/?a=b&xsec_token=abc&c=d") == "https://example.org/?a=b&c=d"


def test_author_gap_first():
    source = {"note":{"author":{"user_id":"me"}}, "comments":[
        {"comment_id":"a","sub_comment_count":10},
        {"comment_id":"b","sub_comment_count":2,"sub_comments":[{"author":{"user_id":"me"}}]}]}
    assert comment_fill.plan_fill(comment_fill.scope(source, 2)) == ("expand", ["b","a"])


def test_full_read_keeps_reply_gaps_beyond_default_depth():
    state = {"target_floors": 10, "full": {"reached_end": True, "floors": 67}}
    assert comment_fill.note_floors(state) == 67
    state["full"]["reached_end"] = False
    assert comment_fill.note_floors(state) == 10


def test_full_read_batches_under_limit():
    state = {"target_floors":20, "floors_done":100000, "full":{"reached_end":True,"floors":67}}
    source = {"comments":[{"comment_id":str(i), "sub_comment_count":10, "sub_comments":[{}]} for i in range(67)]}
    sc = comment_fill._auto_scope(source, 67, state, 300)
    assert (sc["floors"], sc["missing"]) == (33, 297)
    assert comment_fill.plan_fill(sc)[0] == "expand"


def test_transcript_does_not_steal_comment():
    comment = '<div class="lb-comment-text">这里重复</div>'
    old = comment.replace("这里重复","<mark>这里重复</mark>")
    transcript = '<p data-p="0">这里重复</p>'
    assert render._restore_marks(transcript + comment, old) == transcript + old
    assert agentmd.public_links("https://example.org/?a=b&amp;xsec_token=abc&amp;c=d") == "https://example.org/?a=b&amp;c=d"


def test_multiline_substring(tmp_path, monkeypatch):
    body = '<p data-p="2">重复句子开头</p><p data-p="3">重复</p><p data-p="4">重复</p>'
    path = _setup(tmp_path, monkeypatch, body)
    render.set_highlights("xhs-deadbeef01", ["重复句子开头", "重复"], occurrences=[0, 1])
    assert '<p data-p="3"><mark>重复</mark></p><p data-p="4">重复</p>' in path.read_text(encoding="utf8")


def test_public_link_keeps_prose():
    url = 'https://example.org/post'
    assert agentmd.public_links(url + '?xsec_token=ABC-123，请看这里。') == url + '，请看这里。'
    assert agentmd.public_links(url + '?xsec_token=ABC"') == url + '"'
    assert agentmd.public_links(url + r'?xsec\_token=SECRET\_LABEL&b=2') == url + '?b=2'
