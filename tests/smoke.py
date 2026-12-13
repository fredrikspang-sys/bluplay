#!/usr/bin/env python3
"""End-to-end smoke test for bluplay against the fake player (never a real device).

usage: tests/smoke.py [BINARY]        (default ./bluplay; run from the repo root, e.g. "make test")
needs: python3 and the 'pyte' terminal emulator module (pip install pyte) for the UI part;
       without pyte only the command-line checks run.
"""
import os, sys, re, pty, time, fcntl, termios, struct, select, signal, socket, subprocess, tempfile, threading, urllib.request, urllib.parse, shutil, html

HERE = os.path.dirname(os.path.abspath(__file__))
BIN = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else "./bluplay")
BAD = re.compile(rb"AddressSanitizer|runtime error|LeakSanitizer|Segmentation|SUMMARY:|core dumped")
try:
    import pyte
except ImportError:
    pyte = None

fails = 0; total = 0
def ok(name, cond, detail=""):
    global fails, total
    total += 1
    print(("ok   " if cond else "FAIL ") + name + ("" if cond else "   " + str(detail)))
    if not cond: fails += 1

def free_port(kind=socket.SOCK_STREAM):
    s = socket.socket(socket.AF_INET, kind); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p

PORT = free_port(); SPORT = free_port(); WPORT = free_port(); MPORT = free_port(socket.SOCK_DGRAM); DEAD = free_port(socket.SOCK_DGRAM); LPORT = free_port(socket.SOCK_DGRAM); LDEAD = free_port(socket.SOCK_DGRAM)
TMP = tempfile.mkdtemp(prefix="bluplay-test-")
fake = subprocess.Popen([sys.executable, os.path.join(HERE, "fake_player.py"), str(PORT)], env=dict(os.environ, FAKE_QN="20", FAKE_LOG=os.path.join(TMP, "req.log"), FAKE_SETTINGS_PORT=str(SPORT), FAKE_WEB_PORT=str(WPORT)),
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
mdns = subprocess.Popen([sys.executable, os.path.join(HERE, "fake_mdns.py"), str(MPORT),
                         "Living Room=127.0.0.1:%d" % PORT, "Kitchen=127.0.0.2:%d/_musp" % PORT],
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
lsdp = subprocess.Popen([sys.executable, os.path.join(HERE, "fake_lsdp.py"), str(LPORT),
                         "Attic=127.0.0.3:%d" % PORT],
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

def srv(path): return urllib.request.urlopen("http://127.0.0.1:%d%s" % (PORT, path), timeout=10).read().decode()
def status():
    x = srv("/Status"); g = lambda t: (re.search("<%s>(.*?)</%s>" % (t, t), x) or [None, ""])[1]
    return dict(state=g("state"), db=int(g("db") or 0), song=int(g("song") or -1), secs=int(g("secs") or 0))
def qlen(): return len(re.findall(r"<song ", srv("/Playlist")))
for _ in range(100):
    try: srv("/SyncStatus"); break
    except Exception: time.sleep(0.05)

def env(**kw):
    e = {k: v for k, v in os.environ.items() if not k.startswith("BLUPLAY_") and k not in ("XDG_CONFIG_HOME", "XDG_CACHE_HOME")}
    e.update(HOME=TMP, LANG="C.UTF-8", LC_ALL="C.UTF-8", ASAN_OPTIONS="detect_leaks=0", BLUPLAY_MDNS_ADDR="127.0.0.1:%d" % DEAD, BLUPLAY_LSDP_ADDR="127.0.0.1:%d" % LDEAD, BLUPLAY_WEB_PORT=str(WPORT))
    e.update(kw); return e
def run(args, timeout=20, **kw):
    p = subprocess.run([BIN] + args, env=env(**kw), stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout)
    return p.returncode, p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace")
HOSTARG = "127.0.0.1:%d" % PORT

try:
    # ---- command line, configuration, discovery
    rc, out, err = run(["--version"]); ok("--version", rc == 0 and out.startswith("bluplay "), (rc, out))
    rc, out, err = run(["--shares", "--host", HOSTARG]); ok("--shares lists the network shares (301 to the settings port followed)", rc == 0 and out.splitlines() == ["\\\\10.0.0.5\\Media\\Music", "\\\\nas.example\\Rock & Roll"], (rc, out, err))
    rc, out, err = run(["--help"]); ok("--help", rc == 0 and "BLUPLAY_HOST" in out and "--discover" in out and "--ytm-login" in out, (rc, out))
    rc, out, err = run(["--bogus"]); ok("unknown option -> exit 2", rc == 2 and "unknown option" in err, (rc, err))
    rc, out, err = run(["--status", "--no-discover"]); ok("nothing configured, discovery off -> help message", rc == 1 and "no BluOS player configured" in err and "--host" in err, (rc, err))
    os.makedirs(os.path.join(TMP, "emptybin"), exist_ok=True)
    rc, out, err = run(["--status"], PATH=os.path.join(TMP, "emptybin")); ok("discovery finds nothing -> help message", rc == 1 and "none was found" in err, (rc, err))
    rc, out, err = run(["--discover"], BLUPLAY_MDNS_ADDR="127.0.0.1:%d" % MPORT)
    ok("--discover lists both players", rc == 0 and "Living Room" in out and "Kitchen" in out and out.index("Living Room") < out.index("Kitchen") and HOSTARG in out, (rc, out, err))
    rc, out, err = run(["--status"], BLUPLAY_MDNS_ADDR="127.0.0.1:%d" % MPORT)
    ok("--status via discovery uses first player", rc == 0 and "player=" + HOSTARG in out and "using Living Room" in err and "first of several" in err, (rc, out, err))
    rc, out, err = run(["--discover"], BLUPLAY_LSDP_ADDR="127.0.0.1:%d" % LPORT)
    ok("--discover via LSDP lists the attic player", rc == 0 and "Attic" in out and "127.0.0.3:%d" % PORT in out and "lsdp._tcp" in out, (rc, out, err))
    rc, out, err = run(["--discover"], BLUPLAY_MDNS_ADDR="127.0.0.1:%d" % MPORT, BLUPLAY_LSDP_ADDR="127.0.0.1:%d" % LPORT)
    ok("--discover merges mDNS and LSDP without a duplicate Living Room", rc == 0 and out.count("Living Room") == 1 and "Kitchen" in out and "Attic" in out, (rc, out, err))
    rc, out, err = run(["--status", "--host", HOSTARG]); ok("--status --host", rc == 0 and "state=play" in out and "file=/mnt/music/" in out, (rc, out, err))
    def one_shot(resp):
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM); s.bind(("127.0.0.1", 0)); s.listen(1)
        port = s.getsockname()[1]
        def serve():
            s.settimeout(8)
            try: c, _ = s.accept()
            except OSError: return
            c.settimeout(8)
            try:
                data = b""
                while b"\r\n\r\n" not in data and len(data) < 65536:
                    bch = c.recv(4096)
                    if not bch: break
                    data += bch
                c.sendall(resp)
            finally:
                c.close()
        th = threading.Thread(target=serve, daemon=True); th.start()
        r, o, e = run(["--status", "--host", "127.0.0.1:%d" % port, "--no-discover"], timeout=15)
        th.join(3); s.close(); return r, o, e
    empty = b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\nConnection: close\r\n\r\n0\r\n\r\n"
    rc, out, err = one_shot(empty)
    ok("empty chunked /Status is an empty string, not a crash", rc == 0 and "player=127.0.0.1:" in out and "state= " in out and not BAD.search((out + "\n" + err).encode()), (rc, out, err))
    xml = b'<?xml version="1.0"?><status etag="e"><state>pause</state><title1>Chunked</title1><volume>3</volume><db>-1</db><secs>4</secs><totlen>9</totlen><song>0</song><pid>7</pid></status>'
    chunk = b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\nConnection: close\r\n\r\n%x\r\n%s\r\n0\r\n\r\n" % (len(xml), xml)
    rc, out, err = one_shot(chunk)
    ok("chunked /Status with a body still parses", rc == 0 and "state=pause" in out and "title=Chunked" in out and "song=0" in out and not BAD.search(err.encode()), (rc, out, err))
    rc, out, err = run(["--status", "-H", "127.0.0.1", "-p", str(PORT)]); ok("--status -H host -p port", rc == 0 and "state=play" in out, (rc, err))
    rc, out, err = run(["--status"], BLUPLAY_HOST="127.0.0.1", BLUPLAY_PORT=str(PORT)); ok("env BLUPLAY_HOST + BLUPLAY_PORT", rc == 0 and "state=play" in out, (rc, err))
    cfgdir = os.path.join(TMP, ".config", "bluplay"); os.makedirs(cfgdir, exist_ok=True)
    with open(os.path.join(cfgdir, "config"), "w") as f: f.write("# test\nhost = 127.0.0.1    # inline comment\nport = \"%d\"\ndb_offset = -10\n" % PORT)
    rc, out, err = run(["--status"]); ok("config file host/port + db_offset", rc == 0 and "state=play" in out and "db=-50.0 dB" in out, (rc, out, err))
    rc, out, err = run(["--status"], BLUPLAY_HOST="127.0.0.1:1"); ok("env overrides config (bad host fails)", rc == 1, (rc, out))
    rc, out, err = run(["--status", "--host", HOSTARG], BLUPLAY_HOST="127.0.0.1:1"); ok("flag overrides env", rc == 0, (rc, err))
    with open(os.path.join(TMP, "alt.conf"), "w") as f: f.write("host=127.0.0.1:%d\nfoo=bar\n" % PORT)
    rc, out, err = run(["--status", "-c", os.path.join(TMP, "alt.conf")], HOME=os.path.join(TMP, "nohome"))
    ok("-c FILE, unknown key warns", rc == 0 and "unknown setting 'foo'" in err, (rc, err))
    os.remove(os.path.join(cfgdir, "config"))
    rc, out, err = run(["--group", "127.0.0.9", "--host", HOSTARG]); ok("--group adds a player", rc == 0 and 'slave id="127.0.0.9" port="11000"' in srv("/SyncStatus"), (rc, err))
    rc, out, err = run(["--ungroup", "127.0.0.9", "--host", HOSTARG]); ok("--ungroup removes it", rc == 0 and "slave" not in srv("/SyncStatus"), (rc, err))
    rc, out, err = run(["--seek", "100", "--host", HOSTARG]); ok("--seek 100", rc == 0 and 100 <= status()["secs"] <= 102, (rc, err, status()))
    rc, out, err = run(["--seek", "-30", "--host", HOSTARG]); ok("--seek -30 (relative)", rc == 0 and 70 <= status()["secs"] <= 73, (rc, err, status()))
    rc, out, err = run(["--queue", "--host", HOSTARG]); ok("--queue lists 20 tracks", rc == 0 and len(out.strip().splitlines()) == 20, (rc, out[:200]))
    svc = srv("/Services?schemaVersion=35"); ok("/Services lists YTM when signed in", 'name="YTM"' in svc and "YouTube Music" in svc, svc)
    srv("/_x?ytm=0"); svc = srv("/Services?schemaVersion=35"); ok("/Services omits YTM when signed out", 'name="YTM"' not in svc, svc)
    srv("/_x?ytm=1")
    rc, out, err = run(["--ytm-login", "--host", HOSTARG])
    YTMURL = "http://127.0.0.1/credentials?service=YTM&noheader=1&schemaVersion=36"
    ok("--ytm-login when already signed in prints only that", rc == 0 and out == "YouTube Music is already signed in.\n" and err == "" and YTMURL not in out, (rc, out, err))
    ok("piped --ytm-login has no QR when already signed in", "\033[40m" not in out and "\033[107m" not in out and "\u2588" not in out, out[:200])
    def pty_out(args, nrows, ncols, timeout=8):   # winsize is set before exec, so the QR fit check cannot race
        master, slave = pty.openpty()
        fcntl.ioctl(master, termios.TIOCSWINSZ, struct.pack("HHHH", nrows, ncols, 0, 0))
        p = subprocess.Popen([BIN] + args, env=env(TERM="xterm-256color"), stdin=slave, stdout=slave, stderr=slave, start_new_session=True)
        os.close(slave)
        data = b""
        end = time.time() + timeout
        while time.time() < end and p.poll() is None:
            r, _, _ = select.select([master], [], [], 0.05)
            if not r: continue
            try: d = os.read(master, 65536)
            except OSError: break
            if not d: break
            data += d
        if p.poll() is None: p.kill()
        while True:
            r, _, _ = select.select([master], [], [], 0.02)
            if not r: break
            try: d = os.read(master, 65536)
            except OSError: break
            if not d: break
            data += d
        code = p.wait(timeout=2)
        os.close(master)
        return data.decode("utf-8", "replace"), code
    srv("/_x?ytm=0")
    wide, wc = pty_out(["--ytm-login", "--host", HOSTARG], 50, 100)
    wurl = wide.splitlines()[0] if wide.strip() else ""
    ok("--ytm-login on a tty prints the LAN URL then a QR", wurl.startswith("http://127.0.0.1:") and "credentials?" not in wurl and "\033[40m" in wide and "\033[107m" in wide and "YouTube Music is already signed in" not in wide and "Waiting" in wide, (wc, wide[:240]))
    narrow, nc = pty_out(["--ytm-login", "--host", HOSTARG], 10, 40)
    nurl = next((ln for ln in narrow.splitlines() if ln.startswith("http://")), "")
    ok("--ytm-login on a tiny tty prints only the LAN URL", nurl.startswith("http://127.0.0.1:") and "credentials?" not in narrow and "\033[40m" not in narrow and "\033[107m" not in narrow and "YouTube Music is already signed in" not in narrow and "Waiting" in narrow, (nc, narrow[:240]))
    srv("/_x?ytm=1")
    signed, sc = pty_out(["--ytm-login", "--host", HOSTARG], 50, 100)
    ok("--ytm-login on a tty skips the URL and QR when already signed in", sc == 0 and signed.splitlines() == ["YouTube Music is already signed in."] and "\033[40m" not in signed and YTMURL not in signed, (sc, signed[:200]))
    logp = os.path.join(TMP, "req.log"); log_before = os.path.getsize(logp)
    rc, out, err = run(["--qr"])
    ok("--qr needs a value", rc == 2 and "needs a value" in err, (rc, err))
    rc, out, err = run(["--qr", "Z" * 300])
    ok("--qr rejects text past version 10", rc == 1 and out == "" and "too long" in err, (rc, out, err))
    ok("--qr does not contact the player", os.path.getsize(logp) == log_before, "")
    try:
        import segno
    except ImportError:
        segno = None
    try:
        from PIL import Image
        import zxingcpp
    except ImportError:
        Image = zxingcpp = None
    if segno is None and zxingcpp is None:
        print("skip QR decode tests (python modules segno / pillow / zxing-cpp not installed)")
    else:
        def qr_mods(text):
            rows = []
            for line in text.splitlines():
                mods, color, spaces, i, ok = [], None, 0, 0, True
                while i < len(line):
                    if line[i] == "\033" and i + 1 < len(line) and line[i + 1] == "[":
                        j = line.find("m", i + 2)
                        if j < 0 or spaces % 2: ok = False; break
                        if spaces:
                            if color is None: ok = False; break
                            mods.extend([color] * (spaces // 2)); spaces = 0
                        seq = line[i + 2:j]
                        color = 1 if seq == "40" else 0 if seq in ("107", "47") else None if seq in ("0", "") else "bad"
                        if color == "bad": ok = False; break
                        i = j + 1; continue
                    if line[i] == " ":
                        spaces += 1; i += 1; continue
                    ok = None; break  # not a QR line
                else:
                    if spaces % 2 or (spaces and color is None): ok = False
                    elif spaces: mods.extend([color] * (spaces // 2))
                if ok is None: continue
                if not ok or not mods: return None, None
                rows.append(mods)
            if not rows: return None, None
            if len(rows) < 21 or any(len(r) != len(rows[0]) for r in rows): return None, None
            n = len(rows) - 8
            return rows, [row[4:4 + n] for row in rows[4:4 + n]]
        def check_qr(label, text, min_ver):
            rc, out, err = run(["--qr", text])
            full, core = qr_mods(out) if rc == 0 else (None, None)
            ver = (len(core) - 17) // 4 if core else 0
            good = rc == 0 and core is not None and ver >= min_ver
            detail = "v%d rc=%s" % (ver, rc)
            if good and segno is not None:
                q = segno.make(text, error="l", mode="byte", boost_error=False, micro=False)
                ref = [[1 if c else 0 for c in row] for row in q.matrix_iter(scale=1, border=0)]
                good = list(map(list, ref)) == core and q.version == ver and str(q.error) in ("L", "l", "ERROR_LEVEL_L")
                detail = "segno v%s mask %s err %s" % (q.version, q.mask, q.error)
            if good and zxingcpp is not None:
                h, w = len(full), len(full[0]); scale = 8
                im = Image.new("L", (w * scale, h * scale), 255); px = im.load()
                for y in range(h):
                    for x in range(w):
                        if full[y][x]:
                            for dy in range(scale):
                                for dx in range(scale): px[x * scale + dx, y * scale + dy] = 0
                hit = zxingcpp.read_barcode(im)
                good = bool(hit and hit.text == text and hit.ec_level == "L")
                if not good: detail = "zxing %r %s" % (getattr(hit, "text", None), getattr(hit, "ec_level", None))
            ok(label, good, (detail, err))
        check_qr("QR v1 matches", "hi", 1)
        check_qr("QR v5 (longer than an IPv4 sign-in URL)", "http://192.168.1.50/credentials?service=YTM&noheader=1&schemaVersion=36&playnum=1", 5)
        check_qr("QR v7 (long hostname, version info)", "http://" + ("h" * 66) + "/credentials?service=YTM&noheader=1&schemaVersion=36&playnum=1", 7)
        check_qr("QR v10 (unequal blocks)", "K" * 231, 10)
        check_qr("QR of the IPv4 sign-in URL", YTMURL, 4)
    srv("/_x?ytm=0")
    log_before_login = open(logp).read() if os.path.exists(logp) else ""
    t_login = time.time()
    lp = subprocess.Popen([BIN, "--ytm-login", "--host", HOSTARG], env=env(), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    login_out = ""
    end_login = time.time() + 8
    while time.time() < end_login and "Waiting" not in login_out:
        line = lp.stdout.readline()
        if not line: break
        login_out += line
    login_url = login_out.splitlines()[0] if login_out else ""
    redir_ok = False
    lip = ""
    def listen_ip(port):
        ph = "%04X" % port
        try: lines = open("/proc/net/tcp").read().splitlines()
        except OSError: return ""
        for line in lines[1:]:
            parts = line.split()
            if len(parts) < 4: continue
            ip, p = parts[1].split(":")
            if p.upper() != ph or parts[3] != "0A": continue
            return socket.inet_ntoa(int(ip, 16).to_bytes(4, sys.byteorder))
        return ""
    if login_url.startswith("http://127.0.0.1:"):
        import http.client
        try:
            u = urllib.parse.urlparse(login_url)
            lip = listen_ip(u.port or 0)
            conn = http.client.HTTPConnection(u.hostname, u.port or 80, timeout=3)
            conn.request("GET", u.path or "/")
            resp = conn.getresponse(); loc = resp.getheader("Location") or ""
            redir_ok = resp.status in (301, 302, 303) and loc.startswith("https://accounts.google.com/")
            conn.close()
        except Exception:
            redir_ok = False
    srv("/_x?ytm=1")
    login_rest, login_err = lp.communicate(timeout=20)
    log_after_login = open(logp).read() if os.path.exists(logp) else ""
    posted = "POST /credentials" in log_after_login[len(log_before_login):]
    ok("--ytm-login waits, then reports sign-in", lp.returncode == 0 and login_url.startswith("http://127.0.0.1:") and "credentials?" not in login_url
       and "Waiting" in login_out and "YouTube Music signed in." in (login_rest or "") and time.time() - t_login < 20
       and posted and redir_ok, (lp.returncode, login_url, login_out, login_rest, login_err, posted, redir_ok))
    ok("--ytm-login listener 302s to the Google URL from sovi://redirect", redir_ok, (login_url, redir_ok))
    ok("--ytm-login listens on the address it prints, not every interface", lip == "127.0.0.1", lip)
    for bad, label in (
        ("https://evil.example/phish", "--ytm-login refuses a non-Google redirect"),
        ("https://accounts.google.com.evil.example/phish", "--ytm-login refuses a lookalike Google host"),
    ):
        srv("/_x?ytm=0&oauth=" + urllib.parse.quote(bad, safe=""))
        rc, out, err = run(["--ytm-login", "--host", HOSTARG])
        ok(label, rc == 1 and "unexpected response" in err and out.strip() == "", (rc, out, err))
    srv("/_x?oauth=&ytm=1")
    srv("/Add?playnow=1&file=" + urllib.parse.quote("YTM:tracks/DYrByNjvhXQ"))
    rc, out, err = run(["--status", "--host", HOSTARG])
    ok("--status shows a YTM title and AAC 256 kbps", rc == 0 and "Tatry we mgle" in out and "AAC 256 kbps" in out, (rc, out, err))
    srv("/_x?resetq=20&song=0&state=play&vol=40"); srv("/_x?ytm=1"); srv("/_x?sleep=0")

    # ---- --add-service: URL of the player's Music Services page, waits for /Services to change (never POSTs)
    logp = os.path.join(TMP, "req.log")
    for mg, want in (("sovi", "http://127.0.0.1:%d/services?noheader=1&schemaVersion=36" % WPORT), ("ok", "http://127.0.0.1:%d/services?noheader=1&schemaVersion=35" % WPORT)):
        srv("/_x?extra=0&manage=" + mg)
        cut = len(open(logp).read())
        ap = subprocess.Popen([BIN, "--add-service", "--host", HOSTARG], env=env(), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        aurl = ap.stdout.readline().strip()
        page = urllib.request.urlopen(aurl, timeout=5).read().decode() if aurl.startswith("http://127.0.0.1:") else ""
        time.sleep(0.3); srv("/_x?extra=1")
        import threading; tm = threading.Timer(15, ap.kill); tm.start()
        aout = ap.stdout.read(); aerr = ap.stderr.read(); ap.wait(); tm.cancel()   # the rest of stdout, after the URL line
        aout = "".join(["%s\n" % aurl, aout])
        newlog = open(logp).read()[cut:]
        ok("--add-service prints the Music Services URL (%s)" % ("sovi:// ignored, default page" if mg == "sovi" else "unwrapped from /redirectToCp"), aurl == want and "Music Services" in page, (aurl, want, page))
        ok("--add-service (%s) waits, re-reads /Services and lists the new services" % mg, ap.returncode == 0 and "Waiting" in aout and "Streaming services:" in aout
           and "Spotify" in aout and "Tidal" in aout and "TuneIn" in aout and "YouTube Music" in aout and "sovi" not in aout + aerr, (ap.returncode, aout, aerr))
        ok("--add-service only reads (no POST, no /credentials, no sovi)", "POST" not in newlog and "/credentials" not in newlog and "sovi" not in newlog and "/Services" in newlog, newlog)
    srv("/_x?extra=0&manage=ok")

    # ---- full-screen UI in a pseudo-terminal
    if pyte is None:
        print("skip UI tests (python module 'pyte' not installed)")
    else:
        rows, cols = 30, 110
        pid, fd = pty.fork()
        if pid == 0:
            os.execve(BIN, [BIN, "--host", HOSTARG], dict(env(BLUPLAY_MDNS_ADDR="127.0.0.1:%d" % MPORT), TERM="xterm-256color"))
        fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
        scr = pyte.Screen(cols, rows); stream = pyte.ByteStream(scr); raw = [b""]
        def pump(t):
            end = time.time() + t
            while time.time() < end:
                r, _, _ = select.select([fd], [], [], 0.05)
                if r:
                    try: d = os.read(fd, 65536)
                    except OSError: return False
                    if not d: return False
                    raw[0] += d; stream.feed(d)
            return True
        def text(): return "\n".join(scr.display)
        def wait(pred, t=5.0):
            end = time.time() + t
            while time.time() < end:
                try:
                    if pred(): return True
                except Exception: pass
                pump(0.1)
            return pred()
        def key(b, settle=0.4): os.write(fd, b); pump(settle)
        wait(lambda: "Queue (20)" in text() and "Alpha" in text(), 8)
        ok("UI: start screen (album list + queue)", "Queue (20)" in text() and "Albums" in scr.display[2] and "Alpha" in text(), text())
        if os.environ.get("SMOKE_SCREEN"):   # save a text capture of the start screen
            with open(os.environ["SMOKE_SCREEN"], "w") as f: f.write("\n".join(l.rstrip() for l in scr.display) + "\n")
        ok("UI: title line shows playing track", "Track 1" in scr.display[0], scr.display[0])
        ok("UI: progress bar on status line", re.search(r" \[ {5,}\] +\d+:\d\d/3:20 ", scr.display[1]) and (lambda r, e: r[e - 1].bg == "bcbcbc" and r[e - 1].underscore and r[e].bg == "bcbcbc")(scr.buffer[1], scr.display[1].index("] ")) and all(scr.buffer[y][x].bg == "bcbcbc" and scr.buffer[y][x].fg == "000000" for y in (0, 1) for x in (0, cols - 2)) and scr.buffer[3][0].bg == "default", scr.display[1])
        key(b"?"); ok("UI: ? shows help", "bluplay 0.5.0 - help" in text() and "multi-select" in text().lower() and "YouTube Music" in text() and "love" in text().lower(), text())
        key(b"x"); ok("UI: any key closes help", "Queue (20)" in text(), text())
        key(b"G"); ok("UI: G lists other players", wait(lambda: "1 [ ] Kitchen" in scr.display[-1] and "Living Room" not in scr.display[-1], 6), scr.display[-1])
        key(b"1"); ok("UI: 1 groups Kitchen", wait(lambda: "1 [x] Kitchen" in scr.display[-1]) and 'slave id="127.0.0.2"' in srv("/SyncStatus"), scr.display[-1])
        key(b"1"); ok("UI: 1 again ungroups", wait(lambda: "1 [ ] Kitchen" in scr.display[-1]) and "slave" not in srv("/SyncStatus"), scr.display[-1])
        key(b"\x1b", 0.6); ok("UI: Esc closes group list", "Ungrouped: Kitchen" in scr.display[-1], scr.display[-1])
        ok("UI: queue header shows shuffle/repeat", wait(lambda: "Shuffle: OFF  Repeat: off" in scr.display[2]), scr.display[2])
        key(b"s"); ok("UI: s turns shuffle on", wait(lambda: "<shuffle>1</shuffle>" in srv("/Status") and "Shuffle: ON" in scr.display[2]), scr.display[2])
        key(b"s"); ok("UI: s again turns it off", wait(lambda: "<shuffle>0</shuffle>" in srv("/Status") and "Shuffle: OFF" in scr.display[2]), scr.display[2])
        for v, nm in ((0, "queue"), (1, "track"), (2, "off")):
            key(b"r"); ok("UI: r cycles repeat to %s" % nm, wait(lambda: "<repeat>%d</repeat>" % v in srv("/Status") and ("Repeat: " + nm) in scr.display[2]), scr.display[2])
        key(b"m"); ok("UI: m mutes (level kept)", wait(lambda: "<mute>1</mute>" in srv("/Status") and " MUTED" in scr.display[1]) and status()["db"] == -40, scr.display[1])
        key(b"m"); ok("UI: m again unmutes", wait(lambda: "<mute>0</mute>" in srv("/Status") and "MUTED" not in scr.display[1]), scr.display[1])
        srv("/_x?mutelag=2"); key(b"m", 0.15); key(b"m", 0.3)
        ok("UI: m m quickly toggles (Status lags)", "<mute>0</mute>" in srv("/_x?truemute=1") and "MUTED" not in scr.display[1], scr.display[1])
        srv("/_x?mutelag=0"); pump(2.2)
        for v in ("15", "30", "45", "60", "90"):
            key(b"z"); ok("UI: z sets sleep %s min" % v, wait(lambda: "<sleep>%s</sleep>" % v in srv("/Status") and ("sleep %sm" % v) in scr.display[1]), scr.display[1])
        key(b"z"); ok("UI: z cycles sleep back to off", wait(lambda: "<sleep></sleep>" in srv("/Status") and "sleep " not in scr.display[1]), scr.display[1])
        key(b"S"); ok("UI: S stops", wait(lambda: status()["state"] == "stop"), status())
        key(b" "); ok("UI: space plays after stop", wait(lambda: status()["state"] == "play"), status())
        key(b" "); ok("UI: space pauses", wait(lambda: status()["state"] == "pause"), status())
        key(b" "); ok("UI: space resumes", wait(lambda: status()["state"] == "play"), status())
        db0 = status()["db"]; key(b"+"); ok("UI: + raises volume 2 dB", wait(lambda: status()["db"] == db0 + 2), (db0, status()))
        key(b"-"); ok("UI: - lowers volume", wait(lambda: status()["db"] == db0), status())
        ok("UI: volume shown in dB", wait(lambda: ("vol %d.0 dB" % db0) in scr.display[1]), scr.display[1])
        s0 = status()["secs"]; key(b"."); ok("UI: . seeks forward 10 s", wait(lambda: s0 + 9 <= status()["secs"] <= s0 + 13), (s0, status()))
        s0 = status()["secs"]; key(b","); ok("UI: , seeks back 10 s", wait(lambda: s0 - 11 <= status()["secs"] <= s0 - 7), (s0, status()))
        key(b"n"); ok("UI: n skips to next", wait(lambda: status()["song"] == 1), status())
        key(b"\r"); ok("UI: Enter opens album", wait(lambda: "Albums/" in scr.display[2] and scr.display[3].startswith("01 ")), text())
        n0 = qlen(); key(b"a"); ok("UI: a adds track to queue", wait(lambda: qlen() == n0 + 1) and wait(lambda: "Queue (%d)" % (n0 + 1) in text()), (n0, qlen()))
        key(b"h"); ok("UI: h goes up to album list", wait(lambda: scr.display[2].startswith("Library/Albums ") and "Albums/" not in scr.display[2]), scr.display[2])
        key(b"/"); key(b"zul"); key(b"\r")
        ok("UI: / filter", wait(lambda: "[/zul]" in scr.display[2] and "Zulu" in scr.display[3]), text())
        key(b"/"); key(b"\x7f\x7f\x7fALP"); key(b"\r")
        ok("UI: changed filter is case-insensitive substring", wait(lambda: "[/ALP]" in scr.display[2] and scr.display[3].startswith("Alpha") and scr.display[4].startswith("alpha beta") and not scr.display[5].strip()[:1].isalnum()), text())
        key(b"u"); ok("UI: filter still applied after the list is reloaded", wait(lambda: "Updated" in text() and "[/ALP]" in scr.display[2] and scr.display[4].startswith("alpha beta")), text())
        key(b"h"); ok("UI: h clears filter", wait(lambda: "[/" not in scr.display[2]), scr.display[2])
        key(b"g"); key(b"t")
        ok("UI: g+letter jumps", wait(lambda: any(l.startswith("Tango") for l in scr.display[3:])), text())
        selrow = lambda: next((scr.display[y] for y in range(3, rows - 1) if scr.buffer[y][0].reverse), "")
        ok("UI: g+letter selects the first match", selrow().startswith("Tango"), selrow())
        key(b"g"); key(b"x"); ok("UI: g+letter without a match: message, next entry selected", "Nothing starts with 'X'" in text() and selrow().startswith("zebra"), (selrow(), scr.display[-1]))
        key(b"g"); key("æ".encode()); ok("UI: g+æ jumps to Æ (sorted after z)", selrow().startswith("Æsir"), selrow())
        key(b"g"); key(b"0"); ok("UI: g+0 jumps to the first non-letter entry", selrow().startswith("1984"), selrow())
        key(b"g"); key(b"b"); ok("UI: g+b skips leading punctuation ([Bracket])", selrow().startswith("[Bracket]"), selrow())
        key(b"/"); key(b"a"); key(b"\r"); key(b"g"); key(b"o"); ok("UI: g+letter inside a filtered view", "[/a]" in scr.display[2] and selrow().startswith("Oscar"), (scr.display[2], selrow()))
        key(b"h")
        key(b"h"); ok("UI: h to library root", wait(lambda: "Artists" in text() and "Library" in scr.display[2]), scr.display[2])
        rlog = lambda: open(os.path.join(TMP, "req.log")).read()
        key(b"f"); ok("UI: f asks for search text", "Search:" in scr.display[-1], scr.display[-1])
        key(b"x"); key(b"\x1b", 0.6); ok("UI: Esc cancels the search", "q=x" not in rlog() and "Search '" not in scr.display[2], scr.display[2])
        key(b"f"); key(b"\r"); ok("UI: empty search cancels", "Cancelled" in scr.display[-1] and "LocalMusic%3ASearch" not in rlog(), scr.display[-1])
        key(b"f"); key(b"tango"); key(b"\r")
        ok("UI: f searches with the level's searchKey", "/Browse?key=LocalMusic%3ASearch&q=tango" in rlog(), rlog()[-300:])
        ok("UI: search results open as a new level", wait(lambda: "Search 'tango'" in scr.display[2] and scr.display[3].startswith("/ Albums") and scr.display[4].startswith("/ Songs")), text())
        key(b"\r"); ok("UI: Enter opens a result category", wait(lambda: "Search 'tango'/Albums" in scr.display[2] and scr.display[3].startswith("Tango")), text())
        key(b"h"); ok("UI: h goes back to the search results", wait(lambda: "Search 'tango' " in scr.display[2] and "/Albums" not in scr.display[2]), scr.display[2])
        key(b"j"); key(b"\r"); ok("UI: Songs lists matching tracks", wait(lambda: "/Songs" in scr.display[2] and scr.display[3].startswith("01 Tango")), text())
        n0 = qlen(); key(b"a"); ok("UI: a adds a found song", wait(lambda: qlen() == n0 + 1), (n0, qlen()))
        n0 = qlen(); key(b"A"); ok("UI: A plays a found song now", wait(lambda: qlen() == n0 + 1 and "Playing now" in text()), (n0, qlen(), scr.display[-1]))
        key(b"h"); key(b"h"); ok("UI: h h back to the library root", wait(lambda: "Search" not in scr.display[2] and "Artists" in text()), scr.display[2])
        key(b"f"); key(b"qqqzz"); key(b"\r"); ok("UI: no results gives a message, no new level", wait(lambda: "No results for 'qqqzz'" in text()) and "Search" not in scr.display[2], text())
        key(b"f"); key(b"FAIL"); key(b"\r"); ok("UI: search error gives a message", wait(lambda: "Search failed" in text() and "search broke" in text()), scr.display[-1])
        key(b"\x1b[C"); key(b"\x1b[D")
        s0sec = open(os.path.join(TMP, "req.log")).read().count("SEC%3A")
        key(b"j"); key(b"\r"); ok("UI: re-open Albums from root", wait(lambda: "Albums" in scr.display[2] and "Alpha" in text()), scr.display[2])
        nsec = lambda: open(os.path.join(TMP, "req.log")).read().count("SEC%3A")
        ok("UI: re-open Albums uses the cache (no album fetch)", nsec() == s0sec, (s0sec, nsec()))
        key(b"u"); ok("UI: u updates the album list", wait(lambda: "Updated" in text() and nsec() > s0sec), (s0sec, nsec(), scr.display[-1]))
        key(b"\t"); key(b"u"); ok("UI: u in the queue updates it", wait(lambda: "Updated" in text() and "Queue (" in text()), scr.display[-1]); key(b"\t")
        n0 = qlen(); key(b"\t"); key(b"d")
        ok("UI: Tab + d removes one track", wait(lambda: qlen() == n0 - 1) and wait(lambda: "Queue (%d)" % (n0 - 1) in text()), (n0, qlen()))
        n0 = qlen(); key(b"\x1b[1;2B"); key(b"\x1b[1;2B")
        ok("UI: Shift+Down x2 selects 3", "3 selected" in scr.display[2], scr.display[2])
        key(b"d"); ok("UI: d with selection asks", "Remove 3 selected tracks" in text(), scr.display[-1])
        key(b"y"); ok("UI: y removes 3", wait(lambda: qlen() == n0 - 3) and wait(lambda: "Queue (%d)" % (n0 - 3) in text()), (n0, qlen()))
        key(b"v"); key(b"j"); ok("UI: v select mode", "2 selected" in scr.display[2], scr.display[2]); key(b"\x1b", 0.6)
        ok("UI: Esc clears selection", "selected" not in scr.display[2], scr.display[2])
        t0 = re.findall(r"<title>(.*?)</title>", srv("/Playlist")); key(b"J")
        ok("UI: J moves the track down", wait(lambda: (lambda t: t != t0 and sorted(t) == sorted(t0))(re.findall(r"<title>(.*?)</title>", srv("/Playlist")))), srv("/Playlist")[:300])
        key(b"K"); ok("UI: K moves it back up", wait(lambda: re.findall(r"<title>(.*?)</title>", srv("/Playlist")) == t0), srv("/Playlist")[:300])
        key(b"\r"); ok("UI: Enter in queue plays that track", wait(lambda: status()["state"] == "play"), status())
        key(b"P"); ok("UI: P lists presets", wait(lambda: "1 Radio One" in scr.display[-1] and "2 Jazz & Blues" in scr.display[-1]), scr.display[-1])
        key(b"2"); ok("UI: 2 plays preset 2", wait(lambda: "Jazz & Blues" in scr.display[0]), scr.display[0])
        tq = re.findall(r"<title>(.*?)</title>", srv("/Playlist"))
        key(b"w"); ok("UI: w asks for a playlist name", "Save queue as playlist:" in scr.display[-1], scr.display[-1])
        key("My Mix Æ&1".encode()); key(b"\r")
        ok("UI: w + name saves the queue (/Save)", wait(lambda: "<name>My Mix Æ&amp;1</name>" in srv("/Playlists") and "Saved playlist" in text()), (srv("/Playlists"), scr.display[-1]))
        key(b"w"); key(b"Tmp"); key(b"\x1b", 0.6); ok("UI: Esc cancels saving", "Tmp" not in srv("/Playlists"), srv("/Playlists"))
        key(b"w"); key(b"Second"); key(b"\r"); wait(lambda: "Second" in srv("/Playlists"))
        key(b"L"); ok("UI: L lists saved playlists", wait(lambda: "Saved playlists (2)" in scr.display[0] and "My Mix Æ&1" in text() and "Second" in text()), text())
        key(b"\r"); ok("UI: Enter asks before replacing the queue", "Replace the queue" in scr.display[-1], scr.display[-1])
        key(b"n"); ok("UI: n keeps the list open", "Saved playlists" in scr.display[0] and re.findall(r"<title>(.*?)</title>", srv("/Playlist")) == tq, scr.display[0])
        srv("/_x?resetq=3"); pump(0.6)
        key(b"\r"); key(b"y")
        ok("UI: Enter + y loads the playlist (queue replaced, playing)", wait(lambda: re.findall(r"<title>(.*?)</title>", srv("/Playlist")) == tq and status()["state"] == "play") and wait(lambda: "Queue (%d)" % len(tq) in text()), (srv("/Playlist")[:200], text()))
        key(b"L"); key(b"j"); key(b"d"); ok("UI: d asks before deleting a playlist", "Delete saved playlist 'Second'" in scr.display[-1], scr.display[-1])
        key(b"n"); ok("UI: n keeps the playlist", "Second" in srv("/Playlists"), srv("/Playlists"))
        key(b"d"); key(b"y"); ok("UI: d + y deletes it (player's delete actionURL)", wait(lambda: "Second" not in srv("/Playlists") and "Saved playlists (1)" in scr.display[0]), (srv("/Playlists"), text()))
        key(b"\x1b", 0.6); ok("UI: Esc closes the playlist list", wait(lambda: "Queue (" in text() and "Saved playlists" not in text()), text())
        # ---- network shares (N): list, remove (y/n), add (pattern check, password masked), redirects, reindex
        PW = "s3cr3t-Pw&x"
        def shares(): return [html.unescape(html.unescape(x)) for x in re.findall(r'name=&#34;(.*?)&#34; id=&#34;checkbox', urllib.request.urlopen("http://127.0.0.1:%d/Settings?id=networkShares" % SPORT, timeout=10).read().decode())]
        key(b"N"); ok("UI: N lists the network shares", wait(lambda: "Network shares (2)" in scr.display[0] and "[ ] \\\\10.0.0.5\\Media\\Music" in text() and "\\\\nas.example\\Rock & Roll" in text()), text())
        ok("UI: share screen says passwords go unencrypted", "unencrypted" in text(), text())
        key(b"j"); key(b"d"); ok("UI: d asks before removing a share", "Remove share \\\\nas.example\\Rock & Roll?" in scr.display[-1], scr.display[-1])
        key(b"n"); ok("UI: n keeps the share", len(shares()) == 2 and "[ ]" in text(), (shares(), text()))
        key(b" "); key(b"d"); key(b"y", 0.8); ok("UI: space + d + y removes it (form POST, 302 = done)", wait(lambda: "Network shares (1)" in scr.display[0]) and shares() == ["\\\\10.0.0.5\\Media\\Music"] and "Reindex the library now?" in scr.display[-1], (shares(), text()))
        key(b"n"); key(b"a"); ok("UI: a asks for the share path", "Add share (\\\\server\\share):" in scr.display[-1], scr.display[-1])
        key(b"nas/Music\r", 0.8); ok("UI: a bad share path is refused locally", wait(lambda: "must be in the form" in text()) and len(shares()) == 1, text())
        key(b"a"); key(("\\\\nas.example\\Lossless\r").encode()); key(b"fredrik\r"); ok("UI: password prompt", "Password (Enter if none):" in scr.display[-1], scr.display[-1])
        key(PW.encode()); ok("UI: password is masked", "*" * len(PW) in scr.display[-1] and PW not in text(), scr.display[-1])
        key(b"\r", 0.8); ok("UI: share added (POST with user + password)", wait(lambda: "Network shares (2)" in scr.display[0] and "\\\\nas.example\\Lossless" in text()) and '<creds user="fredrik" pwlen="%d"/>' % len(PW) in srv("/_x?creds=1"), (shares(), text()))
        key(b"n"); srv("/_x?shareredirect=1")
        key(b"a"); key(b"//nas.example/Jazz\r"); key(b"\r"); key(b"\r", 0.8)
        ok("UI: 307 redirect re-POSTs the add; / is accepted as \\", wait(lambda: "\\\\nas.example\\Jazz" in shares()), shares())
        key(b"n"); srv("/_x?addurl=main")
        key(b"a"); key(b"\\\\10.0.0.6\\Classical\r"); key(b"\r"); key(b"\r", 0.8)
        ok("UI: add form with an absolute URL on port 11000 is posted there", wait(lambda: "\\\\10.0.0.6\\Classical" in shares()), (shares(), scr.display[-1]))
        key(b"n"); srv("/_x?addurl=settings")
        key(b"a"); key(b"\\\\10.0.0.7\\Wrong Port\r"); key(b"\r"); key(b"\r", 0.8)
        ok("UI: the settings port has no add form (404 shown, nothing added)", wait(lambda: "404" in text()) and "\\\\10.0.0.7\\Wrong Port" not in shares(), (shares(), text()))
        srv("/_x?addurl=rel"); srv("/_x?addsharefail=1")
        key(b"a"); key(b"\\\\10.0.0.8\\Offline\r"); key(b"\r"); key(b"\r", 0.8)
        ok("UI: the player's <error><message> is shown (failed mount adds nothing)", wait(lambda: "the player said: Addshare failed" in text()) and "\\\\10.0.0.8\\Offline" not in shares(), (shares(), text()))
        key(b"a"); key(b"\\\\10.0.0.6\\Classical\r"); key(b"\r"); key(b"\r", 0.8)
        ok("UI: the player's <error> is shown", wait(lambda: "the player said: Share already exists" in text()), text())
        key(b"N"); key(b"I"); ok("UI: I in the share screen asks before reindexing", wait(lambda: "Reindex the library? y/n" in scr.display[-1]), scr.display[-1])
        key(b"y", 1.0); ok("UI: y starts the reindex and closes the share screen", wait(lambda: "Queue (" in text() and "Network shares" not in text()), text())
        wait(lambda: "Indexing done" in text(), 10)
        ok("UI: the password never reaches the screen", PW.encode() not in raw[0], "")
        ok("UI: request log has paths only (no password)", PW not in open(os.path.join(TMP, "req.log")).read() and "POST /cp/AddShare" in open(os.path.join(TMP, "req.log")).read(), "")
        srv("/_x?shares=" + urllib.parse.quote("\\\\10.0.0.5\\Media\\Music|\\\\nas.example\\Rock & Roll"))
        key(b"D"); ok("UI: D asks to clear", "Clear the whole queue" in text(), scr.display[-1])
        key(b"y"); ok("UI: y clears queue", wait(lambda: qlen() == 0) and wait(lambda: "Queue (0)" in text()), qlen())
        key(b"\t"); key(b"A"); ok("UI: A on album plays now", wait(lambda: qlen() > 0), qlen())
        fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", 12, 50, 0, 0)); scr.resize(12, 50); os.kill(pid, signal.SIGWINCH); pump(0.8)
        ok("UI: resize redraws", "Queue (" in scr.display[2], text())
        key(b"q", 1.0)
        code = None
        for _ in range(50):
            p, st = os.waitpid(pid, os.WNOHANG)
            if p: code = os.WEXITSTATUS(st) if os.WIFEXITED(st) else "signal %d" % os.WTERMSIG(st); break
            pump(0.1)
        else:
            os.kill(pid, signal.SIGKILL); os.waitpid(pid, 0); code = "hung"
        ok("UI: q quits cleanly (exit 0, no sanitizer report)", code == 0 and not BAD.search(raw[0]), (code, BAD.search(raw[0])))

        def session(ui_rows=None, ui_cols=None, **kw):   # a fresh UI instance; returns (screen text getter, key sender, quit -> (exit code, raw output))
            ur = rows if ui_rows is None else ui_rows; uc = cols if ui_cols is None else ui_cols
            pid, fd = pty.fork()
            if pid == 0:
                os.execve(BIN, [BIN, "--host", HOSTARG], dict(env(**kw), TERM="xterm-256color"))
            fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", ur, uc, 0, 0))
            sc = pyte.Screen(uc, ur); st = pyte.ByteStream(sc); rw = [b""]
            def pm(t):
                end = time.time() + t
                while time.time() < end:
                    r, _, _ = select.select([fd], [], [], 0.05)
                    if r:
                        try: d = os.read(fd, 65536)
                        except OSError: return
                        if not d: return
                        rw[0] += d; st.feed(d)
            def tx(): return "\n".join(sc.display)
            def wt(pred, t=8.0):
                end = time.time() + t
                while time.time() < end:
                    try:
                        if pred(): return True
                    except Exception: pass
                    pm(0.1)
                return pred()
            def ky(b, settle=0.4): os.write(fd, b); pm(settle)
            def quit():
                os.write(fd, b"q")
                for _ in range(60):
                    p, s = os.waitpid(pid, os.WNOHANG)
                    if p: return (os.WEXITSTATUS(s) if os.WIFEXITED(s) else -1), rw[0]
                    pm(0.1)
                os.kill(pid, signal.SIGKILL); os.waitpid(pid, 0); return "hung", rw[0]
            global sc_raw
            sc_raw = lambda: rw[0]
            return sc, tx, wt, ky, quit
        cache = os.path.join(TMP, ".cache", "bluplay", "albums-127.0.0.1_%d" % PORT)
        ok("UI: album list cached on disk", os.path.exists(cache) and open(cache).read().startswith("bluplay-albums 1\n") and (os.stat(cache).st_mode & 0o777) == 0o600, (cache, oct(os.stat(cache).st_mode & 0o777) if os.path.exists(cache) else None))
        s0 = nsec(); srv("/_x?resetq=3")
        sc, tx, wt, ky, quit = session()
        ok("UI: next start uses the disk cache (no section fetches)", wt(lambda: "31 albums" in tx(), 10) and nsec() == s0, (s0, nsec(), tx()))
        ky(b"g"); ky(b"t"); ok("UI: g+letter works on the cached list", wt(lambda: any(l.startswith("Tango") for l in sc.display[3:])), tx())
        code, rw = quit(); ok("UI: cached session quits cleanly", code == 0 and not BAD.search(rw), (code, BAD.search(rw)))
        with open(cache, "r+") as f: d = f.read(); f.seek(0); f.write(d.replace("Alpha", "Alpxa", 1)[:len(d) - 7]); f.truncate()
        sc, tx, wt, ky, quit = session()
        ok("UI: corrupt cache falls back to a full load", wt(lambda: "31 albums" in tx(), 10) and nsec() > s0 and "Alpha" in tx() and "Alpxa" not in tx(), (s0, nsec(), tx()))
        code, rw = quit()
        fullq = lambda: sum(1 for l in rlog().splitlines() if l == "/Playlist")   # full queue downloads (not ?length=1)
        srv("/_x?resetq=3&song=0&state=play"); f0 = fullq()
        sc, tx, wt, ky, quit = session(BLUPLAY_RANDOM="track")
        filled = wt(lambda: "Queue (6)" in tx(), 15); time.sleep(1.0); nf = fullq() - f0   # (qlen() itself downloads the queue: count first)
        ok("UI: random play fills the queue", filled and qlen() == 6, (qlen(), tx()))
        ok("UI: random fill downloads the full queue at most 2 times (was once per added track + 2)", nf <= 2, nf)
        ky(b"\t"); ky(b"j"); f1 = fullq(); ky(b"\r", 1.0); f2 = fullq()
        ok("UI: Enter in the queue checks it cheaply (no full download)", wt(lambda: status()["song"] == 1) and f2 == f1 and "/Playlist?length=1" in rlog(), (f2, f1))
        code, rw = quit(); ok("UI: random session quits cleanly", code == 0 and not BAD.search(rw), (code, BAD.search(rw)))
        srv("/_x?resetq=3&song=0&state=stop"); f0 = fullq()
        sc, tx, wt, ky, quit = session(BLUPLAY_RANDOM="track")
        filled = wt(lambda: "Queue (" in tx() and status()["state"] == "play", 15); time.sleep(1.0); nf = fullq() - f0
        lg = [l for l in rlog().splitlines() if not l.startswith(("/Status", "/Browse", "/_x"))]; ip = max(i for i, l in enumerate(lg) if l.startswith("/Play?id="))
        ok("UI: random start from stop plays; the refresh after /Play does not re-download the unchanged queue", filled and lg[ip + 1] == "/Playlist?length=1" and nf <= 3, (nf, lg[ip:ip + 3]))
        code, rw = quit(); ok("UI: second random session quits cleanly", code == 0 and not BAD.search(rw), (code, BAD.search(rw)))
        srv("/_x?bigsec=160&resetq=3")   # section P: 160 more albums -> ~55 nextKey pages (more than the old 50-page limit)
        sc, tx, wt, ky, quit = session()
        ok("UI: >50 nextKey pages are all loaded", wt(lambda: re.search(r"\b(\d+) albums", tx()) and int(re.search(r"\b(\d+) albums", tx()).group(1)) == 31 + 160, 20), tx())
        ok("UI: changed library (section counts) reloads, with progress", re.search(rb"Loading albums\.\.\. \d+", sc_raw()) is not None, "")
        ky(b"/"); ky(b"pzz 0160"); ky(b"\r"); ok("UI: last album of the long section is there", wt(lambda: sc.display[3].startswith("Pzz 0160")), tx())
        code, rw = quit(); ok("UI: long listing session quits cleanly", code == 0 and not BAD.search(rw), (code, BAD.search(rw)))
        srv("/_x?loopsec=1"); os.remove(cache)
        sc, tx, wt, ky, quit = session()
        ok("UI: repeated nextKey stops the listing with a warning", wt(lambda: "listing was truncated" in tx() and "Mike" in tx(), 20), tx())
        code, rw = quit(); ok("UI: repeated-nextKey session quits cleanly", code == 0 and not BAD.search(rw), (code, BAD.search(rw)))
        ok("UI: a truncated album list is not cached", not os.path.exists(cache), cache)
        srv("/_x?loopsec=0")

        # ---- sleep at zero (the mock's timer ends; firmware pauses itself or not)
        def vstat():
            x = srv("/Status"); return int(re.search(r"<volume>(-?\d+)</volume>", x).group(1)), re.search(r"<state>(.*?)</state>", x).group(1)
        def acts(n0):   # volume/pause requests bluplay sent since log line n0
            return [l for l in rlog().splitlines()[n0:] if l.startswith(("/Volume", "/Pause", "/Play", "/Stop"))]
        def sleep_session(end, fixed=0, **kw):
            srv("/_x?resetq=3&song=0&state=play&vol=40&sleep=1&fixed=%d" % fixed)
            sc, tx, wt, ky, quit = session(**kw)
            up = wt(lambda: "sleep 1m" in sc.display[1], 10)
            n0 = len(rlog().splitlines()); srv("/_x?sleepend=" + end)
            return sc, tx, wt, ky, quit, n0, up
        levels = lambda a: [int(l.split("level=")[1]) for l in a if l.startswith("/Volume?level=")]
        sc, tx, wt, ky, quit, n0, up = sleep_session("pause&delay=1", BLUPLAY_SLEEP_FADE="3")
        time.sleep(6); pm = acts(n0)
        ok("sleep: firmware pauses itself -> bluplay sends nothing, volume untouched", up and pm == [] and vstat() == (40, "pause"), (up, pm, vstat()))
        code, rw = quit()
        sc, tx, wt, ky, quit, n0, up = sleep_session("none", BLUPLAY_SLEEP_FADE="3")
        done = wt(lambda: "Sleep: paused, volume restored" in tx(), 15); a = acts(n0); lv = levels(a)
        ok("sleep: no firmware pause -> fade, /Pause, restore", up and done and vstat() == (40, "pause") and len(lv) >= 5 and "/Pause" in a
           and a.index("/Pause") == len(a) - 2 and a[-1] == "/Volume?level=40" and all(l.startswith("/Volume?level=") for l in a[:-2]), (up, done, a, vstat()))
        ok("sleep: fade steps strictly decrease, never above the original, only the final restore raises",
           all(x < y for x, y in zip(lv[:-1], [40] + lv[:-2])) and max(lv[:-1]) < 40 and lv[-1] == 40 and "toggle" not in "".join(a), lv)
        code, rw = quit(); ok("sleep: fade session quits cleanly", code == 0 and not BAD.search(rw), (code, BAD.search(rw)))
        sc, tx, wt, ky, quit, n0, up = sleep_session("none", BLUPLAY_SLEEP_FADE="30")
        fading = wt(lambda: len(levels(acts(n0))) >= 2, 10); ky(b"z", 1.0); a = acts(n0)
        ok("sleep: z during the fade restores the volume at once, no pause", up and fading and vstat() == (40, "play") and a[-1] == "/Volume?level=40" and "/Pause" not in a, (up, fading, a, vstat()))
        code, rw = quit()
        sc, tx, wt, ky, quit, n0, up = sleep_session("none", BLUPLAY_SLEEP_FADE="30")
        fading = wt(lambda: len(levels(acts(n0))) >= 2, 10); code, rw = quit(); a = acts(n0)
        ok("sleep: quit during the fade restores the volume", up and fading and code == 0 and vstat() == (40, "play") and a[-1] == "/Volume?level=40" and "/Pause" not in a, (up, fading, code, a, vstat()))
        sc, tx, wt, ky, quit, n0, up = sleep_session("none", fixed=1, BLUPLAY_SLEEP_FADE="3")
        done = wt(lambda: vstat()[1] == "pause", 12); time.sleep(0.5); a = acts(n0)
        ok("sleep: fixed volume -> pause only, no volume calls", up and done and a == ["/Pause"], (up, done, a))
        code, rw = quit(); srv("/_x?fixed=0")
        sc, tx, wt, ky, quit, n0, up = sleep_session("none", BLUPLAY_SLEEP_FADE="off")
        done = wt(lambda: vstat()[1] == "pause", 12); time.sleep(0.5); a = acts(n0)
        ok("sleep: sleep_fade off -> pause only", up and done and a == ["/Pause"] and vstat()[0] == 40, (up, done, a))
        code, rw = quit(); ok("sleep: fade-off session quits cleanly", code == 0 and not BAD.search(rw), (code, BAD.search(rw)))
        sc, tx, wt, ky, quit, n0, up = sleep_session("none", BLUPLAY_SLEEP_FADE="3", BLUPLAY_SLEEP_END="stop")
        done = wt(lambda: "Sleep: stopped, volume restored" in tx(), 15); a = acts(n0)
        ok("sleep_end stop: fade, /Stop (no /Pause), then restore", up and done and vstat() == (40, "stop") and "/Pause" not in a and "/Stop" in a
           and a.index("/Stop") == len(a) - 2 and a[-1] == "/Volume?level=40" and len(levels(a)) >= 5 and all(l.startswith("/Volume?level=") for l in a[:-2]), (up, done, a, vstat()))
        code, rw = quit(); ok("sleep_end stop: session quits cleanly", code == 0 and not BAD.search(rw), (code, BAD.search(rw)))
        sc, tx, wt, ky, quit, n0, up = sleep_session("none", BLUPLAY_SLEEP_FADE="off", BLUPLAY_SLEEP_END="stop")
        done = wt(lambda: "Sleep: stopped" in tx(), 12); time.sleep(0.5); a = acts(n0)
        ok("sleep_end stop + fade off -> /Stop only", up and done and a == ["/Stop"] and vstat() == (40, "stop"), (up, done, a))
        code, rw = quit()
        with open(os.path.join(cfgdir, "config"), "w") as f: f.write("sleep_end = stop\n")
        sc, tx, wt, ky, quit, n0, up = sleep_session("none", BLUPLAY_SLEEP_FADE="off", BLUPLAY_SLEEP_END="pause")
        done = wt(lambda: "Sleep: paused" in tx(), 12); time.sleep(0.5); a = acts(n0)
        ok("sleep_end: env pause overrides config stop", up and done and a == ["/Pause"], (up, done, a))
        code, rw = quit()
        sc, tx, wt, ky, quit, n0, up = sleep_session("none", BLUPLAY_SLEEP_FADE="off")
        done = wt(lambda: "Sleep: stopped" in tx(), 12); time.sleep(0.5); a = acts(n0)
        ok("sleep_end: config stop used without env", up and done and a == ["/Stop"], (up, done, a))
        code, rw = quit(); os.remove(os.path.join(cfgdir, "config"))
        rc, out, err = run(["--sleep-end", "stop", "--sleep-end", "PAUSE", "--status", "--host", HOSTARG]); rc2, out2, err2 = run(["--sleep-end", "halt", "--status", "--host", HOSTARG])
        ok("--sleep-end pause|stop accepted, bad value -> exit 2", rc == 0 and rc2 == 2 and "invalid sleep_end" in err2, (rc, rc2, err2))
        rc, out, err = run(["--status", "--host", HOSTARG], BLUPLAY_SLEEP_END="halt"); rc2, out2, err2 = run(["--sleep-end", "stop", "--status", "--host", HOSTARG], BLUPLAY_SLEEP_END="halt")
        ok("BLUPLAY_SLEEP_END bad value -> message, falls back (CLI still wins)", rc == 0 and "invalid sleep_end" in err and rc2 == 0, (rc, err, rc2))
        rc, out, err = run(["--help"]); ok("--help lists --sleep-end and BLUPLAY_SLEEP_END", "--sleep-end pause|stop" in out and "BLUPLAY_SLEEP_END" in out, "")
        rc, out, err = run(["--no-sleep-fade", "--sleep-fade", "20", "--status", "--host", HOSTARG]); ok("--no-sleep-fade / --sleep-fade SECS accepted", rc == 0, (rc, err))
        rc, out, err = run(["--sleep-fade", "1", "--status", "--host", HOSTARG]); rc2, out2, err2 = run(["--sleep-fade", "soon", "--status", "--host", HOSTARG])
        ok("--sleep-fade bad value -> exit 2", rc == 0 and rc2 == 2 and "invalid sleep_fade" in err2, (rc, rc2, err2))
        ok("sleep: volume never set above the original in any session", all(v <= 40 for v in levels(rlog().splitlines())), "")
        srv("/_x?sleep=0")
        srv("/_x?resetq=20&song=0&state=play&vol=40&fixed=0"); srv("/_x?ytm=1")
        sc, tx, wt, ky, quit = session()
        ok("UI: YTM session starts", wt(lambda: "Queue (20)" in tx() and "Alpha" in tx(), 10), tx())
        ky(b"F"); ok("UI: F with no love action", wt(lambda: "No love action" in tx()), tx()[-200:])
        ky(b"h"); ok("UI: library root offers YouTube Music", wt(lambda: "Artists" in tx() and "YouTube Music" in tx() and "Sign in" not in tx()), tx())
        ok("UI: library root lists streaming services", "Qobuz" in tx() and "TuneIn" in tx() and "Radio Paradise" in tx() and "YouTube Music" in tx(), tx())
        ky(b"g"); ky(b"q"); ky(b"\r"); ky(b"b")
        ok("UI: Qobuz home", wt(lambda: "New Albums" in tx() and "Example Album" in tx(), 8), tx())
        ky(b"g"); ky(b"e"); ky(b"\r")
        ok("UI: Qobuz album opens browseContext", wt(lambda: "Play all" in tx() and "Example Album" in tx() and "Example Song" in tx(), 8), tx())
        ky(b"h"); ky(b"f"); ok("UI: f in Qobuz asks for a search", wt(lambda: "Search Qobuz" in tx()), tx()[-160:])
        cut = len(open(os.path.join(TMP, "req.log")).read()); ky(b"test"); ky(b"\r")
        ok("UI: without /ui/Search, Qobuz falls back to its catalog search once (the mock answers 404 like firmware 4.18) and chains nothing",
           wt(lambda: "Search failed" in tx(), 8) and "/Search?service=Qobuz" in open(os.path.join(TMP, "req.log")).read()[cut:]
           and "/RadioBrowse" not in open(os.path.join(TMP, "req.log")).read()[cut:] and "/Browse?key" not in open(os.path.join(TMP, "req.log")).read()[cut:], tx()[-200:])
        ky(b"h"); ky(b"h"); ky(b"h"); ky(b"g"); ky(b"t"); ky(b"\r")
        ok("UI: TuneIn home", wt(lambda: "For You" in tx() and "Favorites" in tx(), 8), tx())
        ky(b"g"); ky(b"f"); ky(b"\r"); ok("UI: TuneIn shelf lists a station", wt(lambda: "Example Station" in tx(), 8), tx())
        cut = len(open(os.path.join(TMP, "req.log")).read()); ky(b"\r")
        ok("UI: TuneIn station plays via /Play", wt(lambda: "/Play?" in open(os.path.join(TMP, "req.log")).read()[cut:] and "TuneIn" in open(os.path.join(TMP, "req.log")).read()[cut:], 6), open(os.path.join(TMP, "req.log")).read()[cut:][-300:])
        ky(b"h"); ky(b"f"); ok("UI: f in TuneIn asks for a search", wt(lambda: "Search stations" in tx()), tx()[-160:])
        ky(b"news"); ky(b"\r"); ok("UI: TuneIn search lists stations", wt(lambda: "News Radio" in tx() or "Stations" in tx(), 8), tx())
        ky(b"h"); ky(b"h"); ky(b"g"); ky(b"r"); ky(b"j"); ky(b"\r")
        ok("UI: Radio Paradise home", wt(lambda: "The Main Mix" in tx(), 8), tx())
        cut = len(open(os.path.join(TMP, "req.log")).read()); ky(b"g"); ky(b"t"); ky(b"\r")
        ok("UI: Radio Paradise plays via /Play", wt(lambda: "/Play?" in open(os.path.join(TMP, "req.log")).read()[cut:] and "RadioParadise" in open(os.path.join(TMP, "req.log")).read()[cut:], 6), open(os.path.join(TMP, "req.log")).read()[cut:][-300:])
        ky(b"f"); ok("UI: Radio Paradise has no search", wt(lambda: "No search for Radio Paradise" in tx(), 4), tx()[-160:])
        ky(b"h"); ky(b"g"); ky(b"r"); ky(b"\r")
        ok("UI: Airable home (Radio)", wt(lambda: "Most popular stations" in tx(), 8), tx())
        ky(b"h"); ky(b"g"); ky(b"y")
        def ysel():
            return next((sc.display[y] for y in range(3, rows - 1) if sc.buffer[y][0].reverse), "")
        ok("UI: g+y selects YouTube Music", wt(lambda: "YouTube Music" in ysel()), ysel())
        ky(b"\r"); ok("UI: YTM home", wt(lambda: "Library" in tx() and "Speed dial" in tx() and "Mixed for you" in tx() and "Tatry we mgle" not in tx() and "Sign out of YouTube Music" in tx(), 8), tx())
        ky(b"g"); ky(b"l"); ky(b"\r")
        ok("UI: Library opens YTM Favourites", wt(lambda: "Liked song" in tx(), 8), tx())
        ky(b"h"); ky(b"g"); ky(b"s"); ky(b"\r")
        ok("UI: Speed dial shelf lists tracks and cards", wt(lambda: "Tatry we mgle" in tx() and "Extra track" in tx() and "Quiet Ocean" in tx() and "Refleksjon" in tx(), 8), tx())
        ky(b"g"); ky(b"t"); ky(b"\r")
        ok("UI: Enter plays a YTM track (title + AAC)", wt(lambda: "Tatry we mgle" in sc.display[0] and "AAC 256 kbps" in sc.display[1], 8), (sc.display[0], sc.display[1]))
        ky(b"F"); ok("UI: F loves the YTM track", wt(lambda: "Saved to liked songs" in tx(), 6) and "DYrByNjvhXQ" in srv("/_x?loved=1"), (tx()[-200:], srv("/_x?loved=1")))
        rlog = lambda: open(os.path.join(TMP, "req.log")).read()
        cut = len(rlog()); n0 = qlen(); ky(b"a")
        ok("UI: a queues a YTM track (playnow=-1)", wt(lambda: qlen() == n0 + 1 and "playnow=-1" in rlog()[cut:], 6), (n0, qlen(), rlog()[cut:][-240:]))
        ky(b"g"); ky(b"q"); ky(b"\r")
        ok("UI: album card opens browseContext (Play all and Shuffle)", wt(lambda: "Play all" in tx() and "Shuffle" in tx() and "Quiet Ocean" in tx(), 8), tx())
        ok("UI: album opened via browseContext not /Albums screen", "/ui/browseContext?" in rlog() and "type=Album" in rlog() and "url=" in rlog() and "not a screen" not in tx(), rlog()[-500:])
        cut = len(rlog()); ky(b"g"); ky(b"p"); ky(b"\r")
        ok("UI: Play all calls the album player-link", wt(lambda: "shuffle=0" in rlog()[cut:] or "albumid=" in rlog()[cut:], 6), rlog()[cut:][-300:])
        ky(b"h"); ky(b"g"); ky(b"r"); ky(b"\r")
        ok("UI: playlist card opens browseContext", wt(lambda: "Play all" in tx() and "Refleksjon" in tx(), 8), tx())
        ok("UI: playlist opened via browseContext", "/ui/browseContext?" in rlog() and "type=Playlist" in rlog() and "not a screen" not in tx(), rlog()[-500:])
        cut = len(rlog()); ky(b"g"); ky(b"p"); ky(b"\r")
        ok("UI: playlist Play all uses /Load", wt(lambda: "/Load?" in rlog()[cut:] and "service=YTM" in rlog()[cut:], 6), rlog()[cut:][-300:])
        ky(b"h"); ky(b"h"); ky(b"f"); ok("UI: f in YTM asks for a search", wt(lambda: "Search YouTube Music" in tx()), tx()[-120:])
        ky(b"tatry"); ky(b"\r"); ok("UI: YTM search lists Tatry", wt(lambda: "Search 'tatry'" in sc.display[2] and "Tatry we mgle" in tx(), 8), tx())
        cut = len(rlog()); ky(b"\r")
        ok("UI: YTM search plays via /Add", wt(lambda: "topresults" in rlog() and "/RadioBrowse?" in rlog() and "/Add?" in rlog()[cut:] and "DYrByNjvhXQ" in rlog()[cut:], 6), rlog()[cut:][-300:])
        ky(b"h"); ky(b"\x1b[F"); ky(b"\r", 0.3)
        ok("UI: sign-out shows the credentials URL", wt(lambda: "credentials?service=YTM" in tx(), 4), tx()[-160:])
        srv("/_x?ytm=0")
        ok("UI: sign-out completes", wt(lambda: "Signed out of YouTube Music" in tx(), 8), tx()[-200:])
        ok("UI: root offers sign-in after sign-out", wt(lambda: "Sign in to YouTube Music" in tx() and "Qobuz" in tx() and "TuneIn" in tx(), 4), tx())
        code, rw = quit(); ok("UI: YTM session quits cleanly", code == 0 and not BAD.search(rw), (code, BAD.search(rw)))
        srv("/_x?ytm=0")
        sc, tx, wt, ky, quit = session(ui_rows=50, ui_cols=110)
        ok("UI: signed-out start", wt(lambda: "Alpha" in tx(), 10), tx()[:200])
        ky(b"h"); ok("UI: root offers sign-in", wt(lambda: "Sign in to YouTube Music" in tx(), 6), tx())
        ky(b"g"); ky(b"s"); ky(b"\r", 0.3)
        ok("UI: sign-in shows the LAN listener URL", wt(lambda: "Sign in (Esc cancels): http://127.0.0.1:" in tx(), 4), tx()[-200:])
        def qr_paint():
            ndark = nquiet = 0; dark = quiet = None
            for y in range(len(sc.display)):
                for x in range(len(sc.display[y])):
                    c = sc.buffer[y][x]
                    if c.data != " ": continue
                    if c.bg == "black":
                        ndark += 1
                        if dark is None: dark = c
                    elif c.bg in ("brightwhite", "white"):
                        nquiet += 1
                        if quiet is None: quiet = c
            return ndark, nquiet, dark, quiet
        ndark, nquiet, dark, quiet = qr_paint()
        ok("UI: sign-in QR is black modules on a white quiet zone", ndark > 80 and nquiet > 80 and dark is not None and dark.bg == "black"
           and quiet is not None and quiet.bg == "brightwhite", (ndark, nquiet, getattr(dark, "fg", None), getattr(dark, "bg", None), getattr(quiet, "fg", None), getattr(quiet, "bg", None)))
        srv("/_x?ytm=1")
        ok("UI: sign-in opens YouTube Music", wt(lambda: "Signed in to YouTube Music" in tx() and "Speed dial" in tx(), 8), tx()[-240:])
        code, rw = quit(); ok("UI: sign-in session quits cleanly", code == 0 and not BAD.search(rw), (code, BAD.search(rw)))
        srv("/_x?ytm=0")
        sc, tx, wt, ky, quit = session(ui_rows=12, ui_cols=80)
        ok("UI: 12x80 starts", wt(lambda: "Alpha" in tx(), 10), tx()[:240])
        ky(b"h"); ok("UI: 12x80 root offers sign-in", wt(lambda: "Sign in to YouTube Music" in tx(), 6), tx())
        ky(b"g"); ky(b"s"); ky(b"\r", 0.4)
        def qr_bg():
            for y in range(len(sc.display)):
                for x in range(len(sc.display[y])):
                    c = sc.buffer[y][x]
                    if c.data == " " and c.bg in ("black", "brightwhite", "white"): return True
            return False
        ok("UI: terminal too small for the QR shows the URL only", wt(lambda: "Sign in (Esc cancels): http://127.0.0.1:" in tx(), 4) and not qr_bg(), tx()[-200:])
        code, rw = quit(); ok("UI: tiny sign-in session quits cleanly", code == 0 and not BAD.search(rw), (code, BAD.search(rw)))
        srv("/_x?ytm=1")
        # ---- streaming roots: unverified marks, Spotify, add service
        srv("/_x?resetq=20&song=0&state=play&vol=40&fixed=0"); srv("/_x?ytm=1&extra=0&manage=ok")
        sc, tx, wt, ky, quit = session(ui_rows=50, ui_cols=130)
        ok("UI: services session starts", wt(lambda: "Queue (20)" in tx() and "Alpha" in tx(), 10), tx())
        ky(b"h"); ok("UI: root lists the services in the player's order", wt(lambda: "TuneIn" in tx() and "Qobuz" in tx()), tx())
        def at(n): return next((y for y, l in enumerate(sc.display) if ("/ " + n) in l), -1)
        order = [at(n) for n in ("TuneIn", "Qobuz", "Radio  ", "Radio Paradise", "YouTube Music")]
        ok("UI: the order is the player's (TuneIn, Qobuz, Radio, Radio Paradise, YouTube Music)", all(y >= 0 for y in order) and order == sorted(order) and len(set(order)) == 5, order)
        ok("UI: only the account service Qobuz is marked 'not verified'", tx().count("not verified") == 1 and "Qobuz  - not verified" in tx() and "TuneIn  - not" not in tx() and "YouTube Music  - not" not in tx(), tx())
        ky(b"g"); ky(b"q"); ky(b"\r")
        ok("UI: Enter on an unverified service offers sign in or browse anyway", wt(lambda: "Qobuz is not verified: s sign in  b browse anyway" in tx(), 4), tx()[-200:])
        ky(b"\x1b", 0.5)
        ok("UI: Esc cancels the offer", wt(lambda: "not verified: s sign in" not in tx() and "New Albums" not in tx(), 4), tx()[-200:])
        cut = len(open(logp).read()); ky(b"\r"); ky(b"s", 0.5)
        ok("UI: s shows the player's own sign-in page URL (no sovi, no POST)", wt(lambda: "Sign in to Qobuz (Esc closes): http://127.0.0.1:%d/credentials?service=Qobuz&noheader=1" % WPORT in tx(), 4) and "sovi" not in tx(), tx()[-200:])
        def qr_dark():
            return sum(1 for y in range(len(sc.display)) for x in range(len(sc.display[y])) if sc.display[y][x] == " " and sc.buffer[y][x].bg == "black")
        ok("UI: the sign-in page is also shown as a QR", qr_dark() > 80, qr_dark())
        ky(b"\x1b", 0.5)
        ok("UI: Esc closes it and nothing was posted", wt(lambda: "Esc closes" not in tx(), 4) and "POST" not in open(logp).read()[cut:], open(logp).read()[cut:])
        ky(b"\r"); ky(b"b")
        ok("UI: b browses an unverified service anyway", wt(lambda: "New Albums" in tx() and "Example Album" in tx(), 8), tx())
        ky(b"h")
        ky(b"C", 0.5)
        ok("UI: C shows the Music Services URL as text and QR", wt(lambda: "Add a service (Esc closes): http://127.0.0.1:%d/services?noheader=1&schemaVersion=35" % WPORT in tx(), 4) and qr_dark() > 80 and "sovi" not in tx(), tx()[-200:])
        srv("/_x?extra=1")
        ok("UI: the add-service screen closes when the player's services change", wt(lambda: "Esc closes" not in tx() and "Spotify" in tx() and "Tidal" in tx(), 8), tx())
        ok("UI: the new root shows Spotify (play from the Spotify app) and Tidal (not verified)", "Spotify  - play from the Spotify app" in tx() and "Tidal  - not verified" in tx() and tx().count("not verified") == 2, tx())
        ky(b"g"); ky(b"s"); ky(b"\r")
        ok("UI: Enter on Spotify says to play from the Spotify app", wt(lambda: "Spotify: play from the Spotify app" in tx(), 4) and "not verified: s sign in" not in tx(), tx()[-200:])
        ky(b"j"); ky(b"\r")
        ok("UI: Enter on Tidal offers the same choices", wt(lambda: "Tidal is not verified: s sign in" in tx(), 4), tx()[-200:])
        ky(b"\x1b", 0.5)
        cut = len(open(logp).read()); ky(b"C", 0.5); ky(b"\x1b", 0.5)
        ok("UI: C then Esc closes without a change", wt(lambda: "Esc closes" not in tx() and "Spotify" in tx(), 4), tx())
        code, rw = quit(); ok("UI: services session quits cleanly", code == 0 and not BAD.search(rw), (code, BAD.search(rw)))
        srv("/_x?extra=0&manage=ok")

        # ---- the live-style YTM home and search (sanitised captures of a real player in tests/fixtures)
        srv("/_x?resetq=20&song=0&state=play&vol=40&fixed=0"); srv("/_x?ytm=1&extra=0&live=1&cancel=0&searchlag=0&more=0")
        sc, tx, wt, ky, quit = session(ui_rows=60, ui_cols=120, TZ="Europe/Oslo")
        ok("UI: live session starts", wt(lambda: "Queue (20)" in tx() and "Alpha" in tx(), 10), tx())
        ky(b"h"); ky(b"g"); ky(b"y"); ky(b"\r")
        ok("UI: live home arrives as shelves", wt(lambda: "Mixed for you" in tx() and "Speed dial" in tx(), 8), tx())
        hdrs = srv("/_x?uih=/ui/browseMenuGroup")
        ok("UI: every /ui/ request carries the x-sovi headers (schema 7, api 35, zone, context {v:1,Ss:YTM})",
           "schema=7;api=35;tz=Europe/Oslo;ctx={\"v\":1,\"Ss\":\"YTM\"}" in hdrs, hdrs)
        t = tx()
        ok("UI: home has a Library entry and no All/Music/Podcasts filter chips", "/ Library" in t and "Music  - selected" not in t and "Podcasts" not in t, t[:800])
        ok("UI: opening the home sends no /ui/action", "/ui/action" not in rlog(), [u for u in rlog() if "ui/action" in u])
        ok("UI: song rows show the duration", "Example Item 1  - 3:43" in t, t[:900])
        ok("UI: a shelf of covers shows four, then View All (8)", re.search(r"Example Item 9\b", t) and not re.search(r"Example Item 10\b", t) and "View All (8)" in t, t)
        ok("UI: shelf covers show the artist", "Example Item 6  - Test Artist" in t, t[:1200])
        ky(b"/"); ky(b"View All (8)"); ky(b"\r"); ky(b"\r")
        ok("UI: View All opens the full section", wt(lambda: "Example Item 88  - Test Artist - 11 Tracks" in tx() and "Albums for you" not in tx() or "Example Item 88" in tx(), 8), tx())
        ky(b"h"); ky(b"h") if "Mixed for you" not in tx() else None
        ok("UI: back on the home", wt(lambda: "Mixed for you" in tx(), 6), tx())
        cut = len(rlog()); ky(b"/"); ky(b"Example Item 1\r"); ky(b"\r")
        ok("UI: Enter on a song plays the plain /Add (not /ui/prf)", wt(lambda: "/Add?playnow=1&file=YTM" in rlog()[cut:] and "/ui/prf" not in rlog()[cut:], 6), rlog()[cut:][-300:])
        ky(b"/", 0.3); ky(b"\x1b", 0.4)

        ky(b"f"); ok("UI: f asks for a search", wt(lambda: "Search YouTube Music" in tx(), 4), tx()[-160:])
        cut = len(rlog()); ky(b"example"); ky(b"\r")
        ok("UI: search results come in titled sections", wt(lambda: all(w in tx() for w in ("Top Results", "Albums", "Artists", "Playlists", "Songs", "Podcasts", "Episodes")), 10), tx())
        t = tx(); log = rlog()[cut:]
        ok("UI: search uses /ui/Search?forService=YTM&q= and nothing chained after it", "/ui/Search?forService=YTM&q=example" in log and "/RadioBrowse" not in log and "/Browse?key" not in log, log)
        shdr = srv("/_x?uih=/ui/Search")
        ok("UI: the search request carries the headers with the service context", "schema=7;api=35;tz=Europe/Oslo;ctx={\"v\":1,\"Ss\":\"YTM\"}" in shdr, shdr)
        ok("UI: artists are marked, songs show artist and duration", "Example Artist 1  - artist" in t and "Example Song 1  - Example Artist 1 - Example Album 1" in t
           and "Example Album 1  - Example Artist 1 - 9 Tracks" in t, t)
        ok("UI: the service switch of the result screen is not offered as filters", "TuneIn" not in t and "Qobuz" not in t, t)
        ok("UI: sections with more have View All", t.count("View All") >= 4, t.count("View All"))
        ky(b"h")
        # Esc cancels a search in flight, without a fallback request
        srv("/_x?searchlag=3"); cut = len(rlog()); ky(b"f"); ky(b"example"); ky(b"\r", 0.3)
        ok("UI: Searching... is shown at once", wt(lambda: "Searching... (Esc cancels)" in tx(), 2), tx()[-160:])
        t0 = time.time(); ky(b"\x1b", 0.2)
        ok("UI: Esc cancels the search in flight", wt(lambda: "Search cancelled" in tx(), 2) and time.time() - t0 < 2.5, tx()[-160:])
        time.sleep(3.2); ok("UI: a cancelled search does not fall back", "/RadioBrowse" not in rlog()[cut:], rlog()[cut:])
        srv("/_x?searchlag=0")
        # "context canceled" is retried once after ~300 ms, then shown
        srv("/_x?cancel=1"); cut = len(rlog()); ky(b"f"); ky(b"example"); ky(b"\r")
        ok("UI: a context-canceled answer is retried once and then succeeds", wt(lambda: "Top Results" in tx(), 10) and rlog()[cut:].count("/ui/Search?forService=YTM") == 2, (rlog()[cut:], tx()[-120:]))
        ky(b"h"); srv("/_x?cancel=5"); cut = len(rlog()); ky(b"f"); ky(b"example"); ky(b"\r")
        ok("UI: a persistent context-canceled error is shown after the one retry, with no fallback", wt(lambda: "context canceled" in tx() and "Search failed" in tx(), 10)
           and rlog()[cut:].count("/ui/Search?forService=YTM") == 2 and "/RadioBrowse" not in rlog()[cut:], (rlog()[cut:], tx()[-160:]))
        srv("/_x?cancel=0")
        # nextLink: More... appends the next page
        srv("/_x?more=1"); ky(b"f"); ky(b"example"); ky(b"\r")
        ok("UI: a nextLink shows More...", wt(lambda: "More..." in tx(), 10), tx())
        ky(b"/"); ky(b"More\r"); ky(b"\r"); ky(b"h")   # Enter on More..., then h clears the filter
        ok("UI: More... appends the next page in place", wt(lambda: "Example Song 6" in tx() and "Example Song 7" in tx() and "More..." not in tx(), 6), tx())
        mhdr = srv("/_x?uih=/ui/more")
        ok("UI: the nextLink request carries the inherited service context", "schema=7;api=35;tz=Europe/Oslo;ctx={\"v\":1,\"Ss\":\"YTM\"}" in mhdr, mhdr)
        srv("/_x?more=0")
        def to_root():
            for _ in range(5): ky(b"h", 0.2)
        # Qobuz answers /ui/Search itself
        to_root(); ky(b"g"); ky(b"q"); ky(b"\r"); ky(b"b")
        ok("UI: Qobuz opens (browse anyway)", wt(lambda: "New Albums" in tx(), 8), tx())
        cut = len(rlog()); ky(b"f"); ky(b"test"); ky(b"\r")
        ok("UI: Qobuz search uses /ui/Search and shows its sections", wt(lambda: "Example Qobuz Song  - Test Artist - 2:01" in tx() and "Albums" in tx(), 8)
           and "/ui/Search?forService=Qobuz" in rlog()[cut:] and "/Search?service=Qobuz" not in rlog()[cut:], (rlog()[cut:], tx()[-200:]))
        # a listed service whose /ui/Search answer is empty falls back to its own catalog search, once
        to_root(); ky(b"g"); ky(b"t"); ky(b"\r")
        ok("UI: TuneIn opens", wt(lambda: "For You" in tx(), 8), tx())
        cut = len(rlog()); ky(b"f"); ky(b"news"); ky(b"\r")
        ok("UI: an empty /ui/Search answer falls back to the catalog search once", wt(lambda: "News Radio" in tx() or "Stations" in tx(), 8)
           and "/ui/Search?forService=TuneIn" in rlog()[cut:] and rlog()[cut:].count("/RadioBrowse") == 1 and "/Browse?key" not in rlog()[cut:], rlog()[cut:])
        ok("UI: the live session never sent /ui/action", "/ui/action" not in rlog(), [u for u in rlog() if "ui/action" in u])
        code, rw = quit(); ok("UI: live session quits cleanly", code == 0 and not BAD.search(rw), (code, BAD.search(rw)))
        srv("/_x?live=0&cancel=0&searchlag=0&more=0")
finally:
    fake.kill(); mdns.kill(); lsdp.kill(); shutil.rmtree(TMP, ignore_errors=True)
print("\n%d/%d checks passed" % (total - fails, total))
sys.exit(1 if fails else 0)
