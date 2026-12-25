"""理論マイノートの動作テスト（Playwright）

使い方:
  pip install playwright && python -m playwright install chromium
  python tests/run_tests.py
  （手元の Chrome を使う場合: CHROME_PATH=/path/to/chrome python tests/run_tests.py）

- リポジトリ直下を http://localhost:8765/ で配信して index.html を開く
- GitHub API は模擬サーバー（ブラウザ内でルーティング）。本物の GitHub には一切アクセスしない
- 貼り付けテストのデータは、スタディングのマイノートと同じ HTML 構造で、文章は架空のもの
  （予備校の教材の文章は、このリポジトリに絶対に入れないこと）
"""
import functools, http.server, json, os, re, sys, threading
from pathlib import Path
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
PORT = 8765
URL = f"http://localhost:{PORT}/"

# スタディングのマイノートをコピーしたときの HTML 構造を再現した架空データ
STUDYING_LIKE = """<html><body><!--StartFragment--><div id="doc-menu" class="popUp"><ul class="doc-menu-list">
<li><div class="btn_scalable"><span class="percent">100%</span></div></li>
<li class="tool"><label for="span-memory-toggle">暗記ツール</label><div class="onoffswitch">&nbsp;</div></li></ul></div>
<div class="doc_content"><div class="doc_body"><div id="mokuji"><div class="mokuji"><div class="title">目次 Contents</div>
<div id="toc"><ol><li>・<a href="#a">１．テスト用の見出し</a></li></ol></div></div></div>
<div id="doc" class="redactor-editor"><div><h2 id="a">１．テスト用の見出し</h2></div>
<p><span class="span-bold">(１)</span><span class="span-bold">　<span class="span-memory">架空の項目名</span></span></p>
<p>　<span class="span-memory"><span class="touch">サンプル語句</span>を<span class="touch">含む</span>架空の文章である。</span></p>
<p>①　<span class="touch span-memory">一語だけの赤</span></p>
</div>
<p><span class="span-memory">本文の枠の外に出た段落</span></p>
</div></div><!--EndFragment--></body></html>"""

LEGACY = json.dumps({"notes": [{"id": "legacy1", "title": "以前から入っていたノート", "html": "<p>旧データ</p>", "updated": 1000, "folder": ""}],
                     "folders": [], "cur": "legacy1", "zoom": 90, "open": {}})

results = []
def check(name, ok, info=""):
    results.append(ok)
    print(("PASS " if ok else "FAIL ") + name + (f"  ({info})" if info and not ok else ""))


def serve():
    h = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(ROOT))
    http.server.SimpleHTTPRequestHandler.log_message = lambda *a: None
    srv = http.server.ThreadingHTTPServer(("localhost", PORT), h)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


class MockGitHub:
    def __init__(self):
        self.gists = {"old1": {"files": {"riron-mynote.json": {"content": json.dumps(
            {"app": "riron-mynote", "notes": [{"id": "x", "title": "平文の古いデータ", "html": "<p>古い</p>", "updated": 5}]})}}}}
        self.deleted = []

    def __call__(self, route, request):
        H = {"Content-Type": "application/json", "Access-Control-Allow-Origin": "*"}
        m = request.method
        if m == "OPTIONS":
            return route.fulfill(status=204, headers={"Access-Control-Allow-Origin": "*", "Access-Control-Allow-Headers": "*",
                                                      "Access-Control-Allow-Methods": "GET,POST,PATCH,DELETE"})
        if request.headers.get("authorization", "") != "Bearer ghp_TEST":
            return route.fulfill(status=401, body="{}", headers=H)
        path = request.url.split("api.github.com")[1].split("?")[0]
        if path == "/user":
            return route.fulfill(status=200, body='{"login":"me"}', headers=H)
        if path == "/gists" and m == "GET":
            return route.fulfill(status=200, headers=H, body=json.dumps(
                [{"id": k, "files": {n: {} for n in v["files"]}} for k, v in self.gists.items()]))
        if path == "/gists" and m == "POST":
            d = json.loads(request.post_data)
            self.gists["g1"] = {"files": {k: {"content": v["content"]} for k, v in d["files"].items()}, "public": d["public"]}
            return route.fulfill(status=201, body='{"id":"g1"}', headers=H)
        mm = re.match(r"/gists/(\w+)$", path)
        gid = mm.group(1) if mm else None
        if not gid or gid not in self.gists:
            return route.fulfill(status=404, body="{}", headers=H)
        if m == "GET":
            return route.fulfill(status=200, headers=H, body=json.dumps({"id": gid, "files": {
                k: {"content": v["content"], "truncated": False} for k, v in self.gists[gid]["files"].items()}}))
        if m == "PATCH":
            for k, v in json.loads(request.post_data)["files"].items():
                self.gists[gid]["files"][k] = {"content": v["content"]}
            return route.fulfill(status=200, body="{}", headers=H)
        if m == "DELETE":
            self.deleted.append(gid); self.gists.pop(gid)
            return route.fulfill(status=204, headers={"Access-Control-Allow-Origin": "*"})


def idb_titles(pg):
    return sorted(pg.evaluate("""async()=>{const d=await new Promise(r=>{const q=indexedDB.open('rironMyNote',1);q.onsuccess=()=>r(q.result)});
      return await new Promise(r=>{const g=d.transaction('kv').objectStore('kv').get('state');g.onsuccess=()=>r(g.result.notes.filter(n=>!n.trash).map(n=>n.title))})}"""))


def paste(pg, html):
    pg.evaluate("""raw=>{const ed=document.querySelector('#ed');ed.focus();const dt=new DataTransfer();dt.setData('text/html',raw);
      ed.dispatchEvent(new ClipboardEvent('paste',{clipboardData:dt,bubbles:true,cancelable:true}))}""", html)
    pg.wait_for_timeout(300)


def select_chars(pg, a, b):
    pg.evaluate("""([a,b])=>{const ed=document.querySelector('#ed');const tw=document.createTreeWalker(ed,4);let pos=0,n,r=document.createRange(),sa=0,sb=0;
      while(n=tw.nextNode()){const L=n.length;if(!sa&&a<=pos+L){r.setStart(n,a-pos);sa=1}if(!sb&&b<=pos+L){r.setEnd(n,b-pos);sb=1}pos+=L}
      getSelection().removeAllRanges();getSelection().addRange(r)}""", [a, b])


def main():
    srv = serve()
    errors = []
    with sync_playwright() as p:
        kw = {"executable_path": os.environ["CHROME_PATH"]} if os.environ.get("CHROME_PATH") else {}
        b = p.chromium.launch(args=["--no-sandbox"], **kw)
        gh = MockGitHub()

        def dev(legacy=None, touch=False):
            ctx = b.new_context(viewport={"width": 400, "height": 800}, service_workers="block", has_touch=touch, is_mobile=touch)
            ctx.route("https://api.github.com/**", gh)
            if legacy:
                ctx.add_init_script("if(!sessionStorage.getItem('seeded')){localStorage.setItem('rironMyNote.v1',%s);sessionStorage.setItem('seeded','1')}" % json.dumps(legacy))
            pg = ctx.new_page(); pg.on("pageerror", lambda e: errors.append(str(e)))
            pg.goto(URL); pg.wait_for_timeout(600)
            return ctx, pg

        # ---- 赤マーカーの付け外し ----
        _, pg = dev()
        pg.click("#bNew"); pg.click("#ed"); pg.keyboard.type("あいうえおかきくけこ")
        show = lambda: pg.evaluate("()=>document.querySelector('#ed').innerHTML.replace(/<\\/?p>/g,'').replace(/<span class=\"r\">/g,'[').replace(/<\\/span>/g,']')")
        check("書式ボタンは選択がないと押せない", pg.evaluate("()=>document.querySelector('[data-c=red]').disabled"))
        select_chars(pg, 2, 6); pg.click("[data-c=red]"); check("選択範囲を赤に", show() == "あい[うえおか]きくけこ", show())
        check("赤を押しても選択は残る", pg.evaluate("()=>getSelection().toString()") == "うえおか")
        select_chars(pg, 3, 5); pg.click("[data-c=red]"); check("全部赤なら選んだ所だけ解除", show() == "あい[う]えお[か]きくけこ", show())
        select_chars(pg, 1, 4); pg.click("[data-c=red]"); check("赤とそれ以外が混ざれば全部赤", show() == "あ[いうえ]お[か]きくけこ", show())
        select_chars(pg, 0, 3); pg.keyboard.press("Control+b"); check("Ctrl+B で赤", show().startswith("[あいうえ]"), show())
        pg.keyboard.press("Control+z"); check("Ctrl+Z で戻す", show().startswith("あ[いうえ]"), show())

        # ---- スタディング形式の貼り付け ----
        pg.click("#bNew"); pg.click("#ed"); paste(pg, STUDYING_LIKE)
        t = pg.inner_text("#ed")
        check("メニューの 100%・暗記ツール を取り込まない", "100%" not in t and "暗記ツール" not in t, t[:60])
        check("目次は二重にならない", "目次" not in t)
        check("赤の数", pg.evaluate("()=>document.querySelectorAll('#ed .r').length") == 4, str(pg.evaluate("()=>document.querySelectorAll('#ed .r').length")))
        check("太字を保持", pg.evaluate("()=>document.querySelectorAll('#ed b').length") >= 1)
        check("本文枠の外の段落も取り込む", "本文の枠の外に出た段落" in t)
        check("全角スペースを保持", "　架空の項目名" in t or "　サンプル語句" in t, t[:80])

        # ---- 暗記ツール ----
        pg.click(".sw"); pg.wait_for_timeout(300)
        hidden = pg.evaluate("()=>[...document.querySelectorAll('#ed .r')].every(r=>getComputedStyle(r).color==='rgba(0, 0, 0, 0)')")
        check("暗記ツールONで赤が隠れる", hidden)
        pg.click("#ed .t >> nth=0"); pg.wait_for_timeout(200)
        check("語句をタップするとまとまり全体が開く", pg.evaluate("()=>document.querySelector('#ed .t').closest('.r').classList.contains('open')"))
        pg.click("#bNext"); pg.wait_for_timeout(200); n1 = pg.evaluate("()=>document.querySelectorAll('#ed .r.open').length")
        pg.click("#bPrev"); pg.wait_for_timeout(200); n2 = pg.evaluate("()=>document.querySelectorAll('#ed .r.open').length")
        check("次を開く／戻す", n1 == 2 and n2 == 1, f"{n1},{n2}")
        # 「今の位置」に沿った 次を開く・戻す・タップ（赤4つ：0=隠れている,1=開いている）
        state = lambda: pg.evaluate("()=>[...document.querySelectorAll('#ed .r')].map(r=>r.classList.contains('open')?1:0).join('')")
        def reset():
            pg.click(".sw"); pg.wait_for_timeout(100); pg.click(".sw"); pg.wait_for_timeout(150)
        def do(seq):
            out = []
            for a in seq:
                if a == "N": pg.click("#bNext")
                elif a == "P": pg.click("#bPrev")
                else: pg.click(f"#ed .r >> nth={int(a)}")
                pg.wait_for_timeout(120); out.append(state())
            return out
        for name, seq, want in [
            ("最初は一番上から開き、戻すで逆順に隠す", "NNPPN", ["1000", "1100", "1000", "0000", "1000"]),
            ("途中から始めて全部戻したら、その位置から再開", "2NPPN", ["0010", "0011", "0010", "0000", "0010"]),
            ("戻すは直前に開いたものを隠す", "0N3P", ["1000", "1100", "1101", "1100"]),
            ("最後まで来たら次を開くは止まる（上には戻らない）", "2NNN", ["0010", "0011", "0011", "0011"]),
            ("今の位置をタップで閉じたら次はそこから", "NN1N", ["1000", "1100", "1000", "1100"]),
        ]:
            reset(); got = do(seq); check(name, got == want, " ".join(got))
        check("最後まで来たら案内を出す", "最後まで来ました" in pg.inner_text("#atMsg"))
        reset(); pg.click("#bPrev"); check("全部隠れているときの戻すは何もしない", state() == "0000" and "すべて隠れています" in pg.inner_text("#toast"))
        upd = lambda: pg.evaluate("""async()=>{await new Promise(r=>setTimeout(r,600));const d=await new Promise(r=>{const q=indexedDB.open('rironMyNote',1);q.onsuccess=()=>r(q.result)});
          return await new Promise(r=>{const g=d.transaction('kv').objectStore('kv').get('state');g.onsuccess=()=>r(JSON.stringify(g.result.notes.map(n=>n.updated)))})}""")
        before = upd(); reset(); pg.click("#bNext"); pg.wait_for_timeout(700)
        check("暗記ツールをすぐ入れ直して開いても、遅れた保存で閉じない", state().startswith("1"), state())
        check("編集せずに暗記ツールを切り替えても更新日時は変わらない", upd() == before)
        # ---- 暗記の記録 ----
        marks = lambda: pg.evaluate("()=>document.querySelectorAll('#marks .sq.on').length")
        pg.click("#bDone"); pg.wait_for_timeout(200)
        check("暗記したで1マス増える", marks() == 1, str(marks()))
        check("押した直後に取り消しを出す", pg.is_visible("#atoast") and pg.inner_text("#atBtn") == "取り消す")
        pg.click("#atBtn"); pg.wait_for_timeout(200); check("取り消すで元に戻る", marks() == 0, str(marks()))
        pg.click("#bDone"); pg.wait_for_timeout(200); pg.click("#bDone"); pg.wait_for_timeout(200)
        check("1分以内にもう一度押すと確認する", pg.is_visible("#cfDlg") and "さっき記録しました" in pg.inner_text("#cfTtl"))
        pg.click("#cfNo"); check("確認でやめれば増えない", marks() == 1, str(marks()))
        for _ in range(10):
            pg.click("#bDone"); pg.wait_for_timeout(80); pg.click("#cfOk"); pg.wait_for_timeout(80)
        check("11回で2段になる", marks() == 11 and pg.evaluate("()=>document.querySelectorAll('#marks .row10').length") == 2, str(marks()))
        pg.click("#marks"); pg.wait_for_timeout(150)
        check("マスをタップで記録の一覧", pg.is_visible("#recDlg") and pg.evaluate("()=>document.querySelectorAll('#recList [data-rk]').length") == 11)
        pg.click("#recList [data-rk] >> nth=0"); pg.wait_for_timeout(150); pg.click("#recClose")
        check("一覧から1回削除できる", marks() == 10, str(marks()))
        pg.click("#bList"); pg.wait_for_timeout(300)
        row = pg.locator("#list li.nt.cur")
        check("ノート一覧にもマスと回数を出す", row.locator(".sqs .sq.on").count() == 10 and "10回" in row.inner_text(), row.inner_text())
        others = pg.evaluate("""()=>{const r=document.querySelector('#list li.nt.cur');return [...r.parentElement.querySelectorAll('li.nt:not(.cur)')].map(li=>[li.querySelectorAll('.sq.on').length,li.querySelectorAll('.sq.gap').length])}""")
        check("同じフォルダで一番多いノートに足りない分を枠で出す", len(others) > 0 and all(o + g == 10 for o, g in others), str(others))
        pg.click("#drawer .bk", position={"x": 390, "y": 400}); pg.wait_for_timeout(300)
        reset()
        for _ in range(6): pg.click("#bNext"); pg.wait_for_timeout(60)
        check("最後まで来たら暗記したボタンを出す", pg.is_visible("#atoast") and pg.inner_text("#atBtn") == "✓ 暗記した" and "最後まで来ました" in pg.inner_text("#atMsg") or "すべて表示しました" in pg.inner_text("#atMsg"))
        pg.click("#atBtn"); pg.wait_for_timeout(150); pg.click("#cfOk"); pg.wait_for_timeout(150)
        check("そのボタンで記録できる", marks() == 11, str(marks()))

        # ---- 検索 ----
        pg.click("#bNew"); pg.fill("#title", "検索テストA"); pg.click("#ed")
        pg.keyboard.type("第３２条の規定により返還を受ける。"); pg.keyboard.press("Enter")
        pg.keyboard.type("あいうえおかきくけこさしすせそたちつてとなにぬねのはひふへほ。"); pg.keyboard.press("Enter")
        pg.keyboard.type("①の場合も同様。ABCを含む。返還時の扱い。")
        pg.click("#bNew"); pg.fill("#title", "検索テストB"); pg.click("#ed"); pg.keyboard.type("返還はない。"); pg.wait_for_timeout(600)
        def search(word):
            if not pg.is_visible("#q"): pg.click("#bList"); pg.wait_for_timeout(300)
            pg.fill("#q", word); pg.wait_for_timeout(350)
            return pg.inner_text("#list")
        r = search("32 規定")
        check("全角数字を半角で探せる＋複数語のAND", "1件のノート" in r and "検索テストA" in r, r[:80])
        check("ヒットした部分の前後を表示", pg.evaluate("()=>[...document.querySelectorAll('#list .snip mark')].map(m=>m.textContent).join(',')") == "３２,規定")
        check("英字の大文字・小文字を区別しない", "検索テストA" in search("abc"))
        check("丸数字は1と混ざらない", "該当するノートがありません" in search("1の"))
        r = search("返還")
        check("件数を表示（ノート数・か所）", "2件のノート・3か所" in r, r.split("\n")[0])
        check("離れた2か所は前後表示も2つ", pg.locator("#list li.hit:has-text('検索テストA') .snip").count() == 2)
        check("複数語のどれかがない場合は出さない", "該当するノートがありません" in search("返還 存在しない語"))
        search("返還"); pg.locator("#list li.hit:has-text('検索テストA') .snip").nth(1).click(); pg.wait_for_timeout(700)
        check("前後表示をタップするとその場所を開く", pg.input_value("#title") == "検索テストA" and pg.is_visible("#findBar") and "2 / 2" in pg.inner_text("#findInfo"), pg.inner_text("#findInfo"))
        check("ヒット箇所を強調表示", pg.evaluate("()=>!!(window.CSS&&CSS.highlights&&CSS.highlights.has('fh'))"))
        pg.click("#findDown"); check("↓で次のヒットへ（最後の次は最初）", "1 / 2" in pg.inner_text("#findInfo"))
        pg.click("#findUp"); check("↑で前のヒットへ", "2 / 2" in pg.inner_text("#findInfo"))
        pg.click("#ed"); pg.keyboard.press("End"); pg.keyboard.type("x"); pg.wait_for_timeout(200)
        check("本文を編集すると検索バーを閉じる", not pg.is_visible("#findBar"))

        # ---- キーボード表示中の編集 ----
        pg.click("#bNew"); pg.fill("#title", "長いノート"); pg.click("#ed")
        for i in range(30):
            pg.keyboard.type(f"テスト用の行 {i}"); pg.keyboard.press("Enter")
        check("キーボードで画面の大きさを計算し直す設定", "interactive-widget=resizes-content" in pg.evaluate("()=>document.querySelector('meta[name=viewport]').content"))
        pg.set_viewport_size({"width": 400, "height": 420}); pg.wait_for_timeout(300)
        check("キーボード表示中は画面下のバーを隠す", pg.evaluate("()=>document.body.classList.contains('kbd')") and not pg.is_visible(".dock"))
        pg.evaluate("()=>{const t=document.createTreeWalker(document.querySelector('#ed'),4).nextNode();const r=document.createRange();r.setStart(t,0);r.setEnd(t,2);getSelection().removeAllRanges();getSelection().addRange(r)}")
        pg.evaluate("scrollTo(0,99999)"); pg.wait_for_timeout(300)
        top = pg.evaluate("()=>document.querySelector('#tools').getBoundingClientRect().top")
        check("スクロールしても編集用のバーは画面内に残る", 0 <= top < 420, str(top))
        pg.set_viewport_size({"width": 400, "height": 800}); pg.wait_for_timeout(300)
        check("キーボードが閉じたら画面下のバーを戻す", not pg.evaluate("()=>document.body.classList.contains('kbd')") and pg.is_visible(".dock"))

        # ---- スマホ：読む＋ダブルタップで編集（PC は今までどおり） ----
        check("PC は最初から編集できる", pg.evaluate("()=>document.querySelector('#ed').contentEditable") == "true" and not pg.is_visible("#bEditDone"))
        mctx, mp = dev(touch=True)
        mcdp = mctx.new_cdp_session(mp)
        def tap(x, y):
            mcdp.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [{"x": x, "y": y}]})
            mcdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
        editable = lambda: mp.evaluate("()=>document.querySelector('#ed').contentEditable") == "true"
        check("スマホはノートを開くと読む状態（編集できない・書式ボタンなし）", not editable() and not mp.is_visible("#tools"))
        box = mp.evaluate("()=>{const p=document.querySelector('#ed p');const r=p.getBoundingClientRect();return [r.left+30,r.top+r.height/2]}")
        tap(*box); mp.wait_for_timeout(600)
        check("1回のタップでは編集にならず、案内を出す", not editable() and "ダブルタップで編集" in mp.inner_text("#toast"))
        tap(*box); mp.wait_for_timeout(120); tap(*box); mp.wait_for_timeout(300)
        check("ダブルタップで編集になる", editable() and mp.is_visible("#tools") and mp.is_visible("#bEditDone") and mp.evaluate("()=>document.activeElement.id") == "ed")
        mp.wait_for_timeout(400)
        lay = mp.evaluate("()=>[document.querySelector('header').getBoundingClientRect().bottom,document.querySelector('#stick').getBoundingClientRect().bottom,document.querySelector('#tools').getBoundingClientRect().top]")
        check("ダブルタップで編集すると上の帯・タイトル欄が上へ隠れ、書式ボタンが一番上に来る", lay[0] <= 1 and lay[1] <= 1 and abs(lay[2]) < 2, str(lay))
        before = mp.evaluate("()=>document.querySelector('#ed p').textContent")
        mp.keyboard.type("★"); mp.wait_for_timeout(200)
        after = mp.evaluate("()=>document.querySelector('#ed p').textContent")
        check("ダブルタップした場所に文字が入る", "★" in after and not after.endswith("★") and len(after) == len(before) + 1, after[:30])
        mp.click("#bEditDone"); mp.wait_for_timeout(200)
        check("完了で読む状態に戻る", not editable() and not mp.is_visible("#tools"))
        mp.wait_for_timeout(350)
        check("完了で上の帯・タイトル欄が戻る", mp.evaluate("()=>[document.querySelector('header').getBoundingClientRect().top,document.querySelector('#stick').getBoundingClientRect().top>0]") == [0, True])
        mp.click(".sw"); mp.wait_for_timeout(150); mp.click(".sw"); mp.wait_for_timeout(150)
        check("暗記ツールを切ると読む状態", not editable())
        mp.click("#bNew"); mp.wait_for_timeout(300)
        check("新しいノートは編集状態で始まる（タイトル欄は隠さない）", editable() and mp.is_visible("#title") and mp.evaluate("()=>document.querySelector('#stick').getBoundingClientRect().top>0"))
        mp.click("#bBak"); mp.click("#dtSet"); mp.click("[data-mclose]"); mp.wait_for_timeout(150)
        check("この端末の設定で、ダブルタップ編集を切れる", editable() and not mp.is_visible("#bEditDone"))
        mctx.close()

        # ---- 分数の貼り付け（スタディングと同じ構造の架空の式） ----
        FRAC = """<html><body><!--StartFragment--><p style="margin:0">　架空の割合は次による。</p><p style="margin:0"><span data-mce-style="display: inline-block; vertical-align: middle; text-align: center;" style="display: inline-block; vertical-align: middle;"><span data-mce-style="display: block; border-bottom: 1px solid #333;" style="display: block; border-bottom: 1px solid rgb(51, 51, 51);">上の段の<span class="span-memory touch" style="border: 1px solid rgb(221, 0, 0);">サンプル額</span></span><span data-mce-style="display: block;" style="display: block;">下の段の<span class="span-memory touch" style="border: 1px solid rgb(221, 0, 0);">サンプル合計</span></span></span><br></p><p>（注）続きの文。</p><!--EndFragment--></body></html>"""
        pg.click("#bNew"); pg.click("#ed"); paste(pg, FRAC)
        fr = pg.evaluate("""()=>{const f=document.querySelector('#ed .frac');if(!f)return null;const a=f.querySelector('.fn'),b=f.querySelector('.fd');
          return [a.textContent,b.textContent,a.querySelectorAll('.r').length,b.querySelectorAll('.r').length,a.getBoundingClientRect().bottom<=b.getBoundingClientRect().top+1]}""")
        check("分数は分子と分母に分けて取り込む", fr and fr[0] == "上の段のサンプル額" and fr[1] == "下の段のサンプル合計" and fr[2] == 1 and fr[3] == 1, str(fr))
        check("分子が分母の上に出る", fr and fr[4], str(fr))
        pg.wait_for_timeout(600)
        pg.click("#bList"); pg.wait_for_timeout(300); pg.click("#list li.nt.cur button"); pg.wait_for_timeout(400)
        check("分数は保存して開き直しても残る", pg.evaluate("()=>!!document.querySelector('#ed .frac>.fn .r')"))

        # ---- タイトルの見やすさ ----
        pg.click("#bNew"); pg.fill("#title", "001 1-1 テスト用の少し長めの理論名（法32①）の確認用")
        h = pg.evaluate("()=>{const t=document.querySelector('#title');return [t.clientHeight,t.scrollHeight,parseFloat(getComputedStyle(t).lineHeight)]}")
        check("長いタイトルは折り返して全部見える", h[0] >= h[2] * 1.9 and h[1] <= h[0] + 1, str(h))
        pg.click("#title"); pg.keyboard.press("End"); pg.keyboard.press("Enter"); pg.wait_for_timeout(100)
        check("タイトルに改行は入らない", "\n" not in pg.input_value("#title"))
        w = pg.evaluate("()=>[document.querySelector('#title').getBoundingClientRect().width,document.querySelector('.tcard').getBoundingClientRect().width]")
        check("タイトルは横幅いっぱいを使う", w[0] > w[1] * 0.85, str(w))

        # ---- 暗記の記録のまとめ（その日最初の表示・ダッシュボード） ----
        import time as _t
        now = int(_t.time() * 1000); D = 86400000
        recs = {}
        def add(note, ago):
            recs[f"r{len(recs)}"] = {"n": note, "t": now - ago * D}
        for note in ("a", "b", "c"): add(note, 1)
        add("a", 1)                      # 昨日：3題・4回
        for note in ("a", "b"): add(note, 2)   # おととい：2題
        add("b", 3)                      # 3日前：1題
        add("e", 10)                     # 4日前は空き。e は10日やっていない
        seed = json.dumps({"notes": [{"id": i, "title": "架空の理論" + i, "html": "<p>x</p>", "updated": 1, "folder": ""} for i in "abcde"],
                           "folders": [], "cur": "a", "zoom": 100, "open": {}, "recs": recs, "deleted": {"s1": 1}})
        _, sp = dev(legacy=seed, touch=True)
        sp.wait_for_timeout(300)
        body = lambda: sp.inner_text("#stBody")
        check("その日最初に開くと昨日の題数を出す", sp.is_visible("#stDlg") and "昨日は3題覚えました" in body(), sp.is_visible("#stDlg") and body())
        check("連続日数と最少の題数を右上に出す", "3日連続 1題以上暗記中" in body(), body())
        check("直近14日のグラフ", sp.locator("#stBody .bars i").count() == 14)
        colors = sp.evaluate("()=>[getComputedStyle(document.querySelector('#stBody .head .num')).color,getComputedStyle(document.querySelector('#stBody .streak span')).backgroundColor]")
        check("題数は橙、連続表示は黄色", colors == ["rgb(240, 102, 28)", "rgb(255, 239, 173)"], str(colors))
        sp.click("#stClose"); sp.wait_for_timeout(200)
        sp.reload(); sp.wait_for_timeout(800)
        check("同じ日の2回目は出さない", not sp.is_visible("#stDlg"))
        sp.click("#bList"); sp.wait_for_timeout(300); sp.click("#bStats"); sp.wait_for_timeout(300)
        check("一覧からダッシュボードを開ける（総暗記回数・今日・30日）", sp.is_visible("#stDlg") and "総暗記回数\n8回" in body() and "今日\n0題" in body()
              and sp.locator("#stBody .bars i").count() == 30 and "未暗記 1件" in body(), body())
        sp.go_back(); sp.wait_for_timeout(300)
        check("戻る操作でダッシュボードを閉じる", not sp.is_visible("#stDlg") and sp.url.startswith(URL))
        sp.click("#bList"); sp.wait_for_timeout(300); sp.click("#bStats"); sp.wait_for_timeout(300)
        check("7日以上やっていないノートだけ並ぶ", sp.locator("#stBody .old").count() == 1, str(sp.locator("#stBody .old").count()))
        sp.click("#stBody .old >> nth=0"); sp.wait_for_timeout(300)
        check("しばらくやっていないノートをタップして開く", not sp.is_visible("#stDlg") and sp.input_value("#title") == "架空の理論e", sp.input_value("#title"))

        # ---- スワイプで一覧 ----
        ctx, pg = dev(touch=True)
        cdp = ctx.new_cdp_session(pg)
        def swipe(x0, y0, x1, y1):
            cdp.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [{"x": x0, "y": y0}]})
            for i in range(1, 9):
                cdp.send("Input.dispatchTouchEvent", {"type": "touchMove", "touchPoints": [{"x": x0 + (x1 - x0) * i / 8, "y": y0 + (y1 - y0) * i / 8}]}); pg.wait_for_timeout(25)
            cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []}); pg.wait_for_timeout(350)
        on = lambda: pg.evaluate("()=>document.querySelector('#drawer').classList.contains('on')")
        swipe(100, 450, 320, 455); check("右スワイプで一覧が開く", on())
        swipe(300, 400, 60, 405); check("左スワイプで一覧が閉じる", not on())
        swipe(10, 450, 300, 455); check("画面の端からのスワイプは無視", not on())
        swipe(200, 600, 220, 300); check("縦スクロールでは開かない", not on())
        swipe(100, 450, 320, 455); pg.go_back(); pg.wait_for_timeout(300); check("戻るで一覧だけ閉じる", not on() and pg.url == URL)

        # ---- 保存先の移行と暗号化同期（模擬GitHub、2台） ----
        pcx, pc = dev(LEGACY)
        check("旧保存場所から IndexedDB へ移行", idb_titles(pc) == ["以前から入っていたノート"], str(idb_titles(pc)))
        check("移行後に旧データを消す", pc.evaluate("()=>localStorage.getItem('rironMyNote.v1')===null"))
        def connect(pg, pw):
            pg.click("#bBak"); pg.fill("#tokIn", "ghp_TEST"); pg.fill("#passIn", pw); pg.fill("#passIn2", pw); pg.click("#bConn"); pg.wait_for_timeout(2500)
            return pg.inner_text("#toast")
        def sync(pg):
            if not pg.is_visible("#modal"): pg.click("#bBak")
            pg.click("#bSyncNow"); pg.wait_for_timeout(1500); pg.click("[data-mclose]")
        check("PC 接続", "接続しました" in connect(pc, "correct-horse-1"))
        check("暗号化前の古い同期データの削除確認", pc.is_visible("#cfDlg")); pc.click("#cfOk"); pc.wait_for_timeout(500)
        check("古い同期データを取り込んでから削除", gh.deleted == ["old1"] and "平文の古いデータ" in idb_titles(pc))
        pc.click("[data-mclose]")
        c = gh.gists["g1"]["files"]["riron-mynote.enc"]["content"]
        check("GitHub 上は暗号文だけ", c.startswith("RMNE1:") and not re.search(r"[ぁ-んァ-ン一-龥]", c))
        check("Gist は非公開", gh.gists["g1"]["public"] is False)
        pc.click("#bNew"); pc.fill("#title", "テスト理論1"); pc.click("#ed"); pc.keyboard.type("PC本文"); pc.wait_for_timeout(500); sync(pc)
        phx, ph = dev()
        check("違う合言葉は拒否", "合言葉が違います" in connect(ph, "wrong-password")); ph.click("[data-mclose]")
        check("正しい合言葉で接続", "接続しました" in connect(ph, "correct-horse-1")); ph.click("[data-mclose]")
        check("未編集のサンプルは同期に持ち込まない", "使い方" not in idb_titles(ph), str(idb_titles(ph)))
        ph.click("#bList"); ph.click("text=テスト理論1"); ph.click("#ed"); ph.keyboard.press("End"); ph.keyboard.type("＋スマホ"); ph.wait_for_timeout(500)
        sync(ph); sync(pc)
        check("スマホの編集が PC に届く", pc.inner_text("#ed") == "PC本文＋スマホ", pc.inner_text("#ed"))
        mk = lambda pg: pg.evaluate("()=>document.querySelectorAll('#marks .sq.on').length")
        pc.click("#bDone"); pc.wait_for_timeout(300); sync(pc); sync(ph)
        check("PC の暗記の記録がスマホに届く", mk(ph) == 1, str(mk(ph)))
        ph.click("#bDone"); ph.wait_for_timeout(200)
        if ph.is_visible("#cfDlg"): ph.click("#cfOk")
        sync(ph); sync(pc)
        check("両方の記録が足し合わされる", mk(pc) == 2 and mk(ph) == 2, f"{mk(pc)},{mk(ph)}")
        ph.click("#marks"); ph.click("#recList [data-rk] >> nth=0"); ph.click("#recClose"); sync(ph); sync(pc)
        check("記録の削除も同期される（復活しない）", mk(pc) == 1 and mk(ph) == 1, f"{mk(pc)},{mk(ph)}")
        ph.reload(); ph.wait_for_timeout(2500); ph.click("#bBak")
        check("開き直しても合言葉の再入力は不要", ph.inner_text("#syncInfo").startswith("同期済み"), ph.inner_text("#syncInfo")); ph.click("[data-mclose]")

        # ---- オフライン（Service Worker 有効） ----
        ctx = b.new_context(viewport={"width": 400, "height": 800}); pg = ctx.new_page(); pg.on("pageerror", lambda e: errors.append(str(e)))
        pg.goto(URL); pg.wait_for_timeout(1500)
        ctx.set_offline(True); pg.reload(); pg.wait_for_timeout(800)
        check("オフラインで起動できる", pg.evaluate("()=>document.querySelectorAll('#ed .r').length") > 0)

        b.close()
    srv.shutdown()
    check("ページ内のエラーなし", not errors, "; ".join(errors[:3]))
    print(f"\n{sum(results)}/{len(results)} passed")
    sys.exit(0 if all(results) else 1)


if __name__ == "__main__":
    main()
