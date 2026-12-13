#!/usr/bin/env python3
"""Minimal fake BluOS player for testing bluplay without real hardware.

Implements the subset of the BluOS HTTP API that bluplay uses (/Status with long-poll,
/SyncStatus, /Playlist, /Browse, /Add, /Play, /Pause, /Skip, /Back, /Volume, /Delete,
/Clear, /Reindex, /Stop, /Move, /Sleep, /Presets, /Preset, /Volume?mute,
/Save, /Playlists, saved playlists under /Browse?key=BluOS:, /Load, /Delete?name=,
/Services, and the YouTube Music screens under /ui plus /Search and /Action) on 127.0.0.1,
backed by a small invented music library.

Network shares (music library), shaped like a NAD C390 (BluOS 4.18), with invented addresses:
  PORT    /Settings?id=... answers 301 to the settings port (like the real player: 11000 -> 11001);
          POST /cp/AddShare (sharename, username, password) is handled here, as on the real player; its errors
          are <error><message>..</message></error> like the player's
  PORT+1  /Settings?id=networkShares|addShare|library; POST /cp/AddShare answers 404 (like the real 11001)
          (FAKE_SETTINGS_PORT overrides the port)
  PORT+2  stands in for the player's port 80: POST /findremoveshares (PATH=on&remove=...) answers 302 to /sharecfg
          (FAKE_WEB_PORT overrides the port)
  /_x?shares=PATH1|PATH2 sets the share list (empty: none); /_x?shareredirect=1 makes the next POST /cp/AddShare
  answer 307 to /cp/AddShare2 (which adds); /_x?addurl=main|settings|rel points the add form at PORT, at the
  settings port (404) or back to the relative /cp/AddShare; /_x?addsharefail=1 makes the next add answer
  <error><message>Addshare failed</message></error> (a share the player cannot mount); /_x?creds=1 -> <creds user=".." pwlen="N"/> of the last add.
  Passwords are kept only as a length; FAKE_LOG gets request paths, never bodies.

usage: fake_player.py [PORT]            (default 11000)
env:   FAKE_QN=N    initial queue length (default 4)
       FAKE_LAT=MS  added latency per request (default 0)
       FAKE_LOG=F   log request paths to file F

Test-only control endpoint: /_x?resetq=N&song=I&state=play|pause|stop&vol=V
  /_x?bigsec=N adds N albums to section P (paged 3 at a time: many nextKey pages)
  /_x?loopsec=1 makes section L answer with a nextKey that repeats forever
  /_x?sleep=N sets the sleep timer to N minutes; /_x?sleepend=pause|none[&delay=S] ends it (sleep field empty) and
       either pauses the player (after S seconds, like most BluOS firmware) or keeps playing (like the NAD)
  /_x?fixed=1 fixed volume (/Status and /Volume report -1, level changes are ignored)
  /_x?ytm=0|1  YouTube Music signed out / in (default in). /_x?loved=1 lists love actions received.
  /_x?extra=0|1  the player also offers Spotify and Tidal (default 0: not enabled). /_x?manage=sovi|ok sets the url of
       <services> to a sovi:// link (must be ignored) or back to /redirectToCp?href=/services?... (default).
  /_x?live=1  the YTM home, its View All pages and /ui/Search answer like the live player (sanitised captures in
       tests/fixtures/*-live.xml); the home is a flat list of section links unless the request carries the x-sovi-ui-*
       headers. /ui/Search lists LocalMusic, Qobuz, Airable, TuneIn and YTM; YTM and Qobuz answer a search (the others answer
       an empty screen, so the service's own catalog search is the fallback). /_x?cancel=N: the next N /ui/Search?q= answers are an infoPanel "context canceled".
       /_x?searchlag=S delays /ui/Search?q= by S seconds. /_x?uih=<path> returns the x-sovi headers last seen on <path>
       ("schema=7;api=35;tz=..;ctx={json}", empty when none). /_x?more=1 adds a nextLink to the YTM search Songs list
       (synthetic: the live format of nextLink is the Nightdeck one, a bare <list> answers a GET of its url).
  The web port serves /services (the Music Services page) and /credentials?service=<id> (any service).
"""
import http.server, socketserver, urllib.parse as up, sys, time, os, random, hashlib, threading, re
from xml.sax.saxutils import escape, quoteattr as qa

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 11000
LAT = int(os.environ.get("FAKE_LAT", "0")) / 1000.0
LOG = open(os.environ["FAKE_LOG"], "w") if os.environ.get("FAKE_LOG") else None
COND = threading.Condition()
random.seed(1)

NAMES = ["Alpha", "alpha beta", "Bravo", "[Bracket]", "Charlie", "Æsir", "Øresund", "Åland", "Zulu", "zebra",
         "(c) Cee", "1984", "Delta", "Echo", "Foxtrot", "Golf", "Gamma", "Hotel", "india", "Juliet", "Kilo",
         "Lima", "Mike", "November", "Oscar", "Papa", "Quebec", "Romeo", "Sierra", "Tango", "Uniform"]
ALBUMS = [dict(n=n, a="Artist %d" % i, tracks=["%02d %s t%d" % (k + 1, n, k + 1) for k in range(random.randint(1, 6))])
          for i, n in enumerate(NAMES)]
MUSIC_ROOT = "/mnt/music"

def tfile(i, k): return "%s/%s/%s.flac" % (MUSIC_ROOT, ALBUMS[i]["n"], ALBUMS[i]["tracks"][k])
def make_queue(n): return [dict(t="Track %d" % (i + 1), a="Queue Artist", b="Queue Album", f="%s/queue/%02d.flac" % (MUSIC_ROOT, i + 1)) for i in range(n)]

Q = make_queue(int(os.environ.get("FAKE_QN", "4")))
S = {"state": "play", "vol": 40, "db": -40, "pid": 1, "song": 0, "base": 0.0, "t0": time.time(), "idx_t0": 0, "idx_dur": 0, "shuffle": 0, "repeat": 2, "mute": 0, "sleep": 0, "fixed": 0}
EXTRA = {"on": 0, "manage": "ok", "live": 0, "cancel": 0, "lag": 0.0, "more": 0}
UIH = {}   # path -> x-sovi headers of the last request
def fx(name):
    t = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", name), encoding="utf-8").read()
    return t[t.index("?>") + 2:].lstrip() if t.startswith("<?xml") else t   # /_x?extra=0|1, /_x?manage=sovi|ok
YTM = {"on": 1, "filter": "music"}   # /_x?ytm=0|1; filter set by /ui/action?Cfilter=
OAUTH = {"href": ""}   # /_x?oauth=URL replaces the Google sign-in redirect (empty = accounts.google.com)
LOVED = []
YTM_TITLES = {
    "YTM:tracks/DYrByNjvhXQ": ("Tatry we mgle", "YouTube Music", "Speed dial"),
    "YTM:tracks/abcdefghijk": ("Second song", "YouTube Music", "Speed dial"),
    "YTM:tracks/EXTRA123456": ("Extra track", "YouTube Music", "Speed dial"),
    "YTM:tracks/ie1mal-mjus": ("тихий океан 2025", "неаринаменя", "тихий океан 2025"),
    "YTM:tracks/PODCAST1234": ("A podcast", "YouTube Music", "Podcasts"),
    "YTM:tracks/LIKED123456": ("Liked song", "YouTube Music", "Library"),
}
PRESETS = [dict(id=1, name="Radio One"), dict(id=2, name="Jazz & Blues")]   # /Presets, /Preset?id=N
SLEEPS = [15, 30, 45, 60, 90, 0]   # each /Sleep steps the timer
DELLOG = []
SAVED = {}   # saved playlists (/Save?name=): name -> copy of the queue

def secs(): return int(S["base"] + (time.time() - S["t0"] if S["state"] == "play" else 0))
MLAG = {"lag": 0.0, "t": 0.0, "old": 0}   # /_x?mutelag=S: /Status reports the previous mute value for S seconds after a change (like the real player)
def smute(): return MLAG["old"] if time.time() < MLAG["t"] + MLAG["lag"] else S["mute"]
def setpos(b=0.0): S["base"] = b; S["t0"] = time.time()
def bump():
    with COND: COND.notify_all()
def idxn():
    if not S["idx_dur"]: return 0
    e = time.time() - S["idx_t0"]
    return 0 if e >= S["idx_dur"] else 1 + int(e * 500)
def core():
    s = Q[S["song"]] if 0 <= S["song"] < len(Q) else None
    ytm = bool(s and s["f"].startswith("YTM:"))
    fmt = "AAC 256\u2009kb/s" if ytm else "FLAC 16/44.1"   # thin space, as on the player
    extra = ""
    if ytm:
        love = up.quote(s["f"][4:], safe="")
        extra = ('<service>YTM</service><quality>256</quality><actions>'
                 '<action name="love" url="/Action?service=YTM&amp;love=%s" type="thumbs" text="Love"/>'
                 '</actions>') % love
    return ("<state>%s</state><pid>%d</pid><song>%d</song><title1>%s</title1><title2>%s</title2><title3>%s</title3>"
            "<volume>%d</volume><db>%d</db><totlen>200</totlen><indexing>%d</indexing><streamFormat>%s</streamFormat>"
            "<shuffle>%d</shuffle><repeat>%d</repeat><mute>%d</mute>%s<sleep>%s</sleep>%s%s") % (
        S["state"], S["pid"], S["song"], escape(s["t"]) if s else "", escape(s["a"]) if s else "", escape(s["b"]) if s else "",
        -1 if S["fixed"] else S["vol"], S["db"], idxn(), escape(fmt), S["shuffle"], S["repeat"], smute(),
        ("<muteDb>%d</muteDb>" % S["db"]) if smute() else "", S["sleep"] or "", extra,
        ("<fn>%s</fn>" % escape(s["f"])) if s else "")
def etag(c): return hashlib.md5(c.encode()).hexdigest()
def sect(n): return n[:1].upper() if n[:1].isalpha() and n[:1].isascii() else "#"
def aitem(i):
    a = ALBUMS[i]
    return '<item browseKey=%s contextMenuKey=%s playURL=%s text=%s text2=%s type="album"/>' % (
        qa("ALB:%d" % i), qa("CMA:%d" % i), qa("/Add?playnow=1&album=%d" % i), qa(a["n"]), qa(a["a"]))
def skey(cat, q):   # browseKey of a search category, shaped like the real player's
    return "LocalMusic:%s/%s" % (cat, up.quote("/library/v1/%ss?expr=" % cat, safe="") + up.quote(q, safe="") + "&service=LocalMusic")
def search(k, q):
    """/Browse?key=LocalMusic:Search&q=TEXT -> menu of categories with hits; LocalMusic:Song/... etc. -> the hits"""
    if k == "LocalMusic:Search":
        if q == "FAIL": return '<error><detail>search broke</detail></error>'
        q = q.lower(); cats = []
        if any(q in a["a"].lower() for a in ALBUMS): cats.append(("Artist", "Artists"))
        if any(q in a["n"].lower() for a in ALBUMS): cats.append(("Album", "Albums"))
        if any(q in t.lower() for a in ALBUMS for t in a["tracks"]): cats.append(("Song", "Songs"))
        return '<browse serviceName="Library" type="menu">%s</browse>' % "".join(
            '<item browseKey=%s text=%s type="link"/>' % (qa(skey(c, q)), qa(n)) for c, n in cats)
    cat, rest = k[len("LocalMusic:"):].split("/", 1)
    q = up.parse_qs(up.unquote(rest).split("?", 1)[1])["expr"][0].lower()
    if cat == "Album": return '<browse serviceName="Library">%s</browse>' % "".join(aitem(i) for i, a in enumerate(ALBUMS) if q in a["n"].lower())
    if cat == "Artist": return '<browse serviceName="Library">%s</browse>' % "".join(
        '<item browseKey=%s text=%s type="artist"/>' % (qa("ART:%d" % i), qa(a["a"])) for i, a in enumerate(ALBUMS) if q in a["a"].lower())
    return '<browse serviceName="Library" type="tracks">%s</browse>' % "".join(
        '<item text=%s title=%s type="track" playURL=%s contextMenuKey=%s/>' % (qa(t), qa(t), qa("/Add?playnow=1&file=" + up.quote(tfile(i, j))), qa("CMT:%d:%d" % (i, j)))
        for i, a in enumerate(ALBUMS) for j, t in enumerate(a["tracks"]) if q in t.lower())
def qobuz_search(k, q=""):
    q = (q or "").lower()
    if k == "Qobuz:Search":
        return ('<browse serviceName="Qobuz" searchKey="Qobuz:Search" type="menu">'
                '<item browseKey="Qobuz:Artist" text="Artists" type="link"/>'
                '<item browseKey="Qobuz:Album" text="Albums" type="link"/>'
                '<item browseKey="Qobuz:Song" text="Songs" type="link"/>'
                '<item browseKey="Qobuz:Playlist" text="Playlists" type="link"/></browse>')
    if k == "Qobuz:Song":
        if q and "nope" in q: return '<browse serviceName="Qobuz" type="tracks"></browse>'
        return ('<browse serviceName="Qobuz" type="tracks">'
                '<item text="Example Song" type="track" playURL="/Add?playnow=1&amp;file=Qobuz:tracks/song001"/></browse>')
    return '<browse serviceName="Qobuz"></browse>'
def browse(k, q=""):
    if k == "Qobuz:Search" or k.startswith("Qobuz:"): return qobuz_search(k, q)
    if k == "LocalMusic:Search" or k.startswith(("LocalMusic:Artist/", "LocalMusic:Album/", "LocalMusic:Song/")): return search(k, q)
    if k == "LocalMusic:":
        return ('<browse serviceName="Library" searchKey="LocalMusic:Search"><item browseKey="LocalMusic:bySection:Artist/x" text="Artists" type="link"/>'
                '<item browseKey="LocalMusic:bySection:Album/x" text="Albums" type="link"/></browse>')
    if k.startswith("LocalMusic:bySection:Album"):
        return '<browse serviceName="Library" type="sections">%s</browse>' % "".join(
            '<item browseKey=%s text=%s text2="%d" type="section"/>' % (qa("SEC:" + c), qa(c), sum(sect(a["n"]) == c for a in ALBUMS))
            for c in sorted(set(sect(a["n"]) for a in ALBUMS)))   # text2 = album count per section, as on the real player
    if k.startswith("LocalMusic:bySection:Artist"):
        return '<browse serviceName="Library">%s</browse>' % "".join(
            '<item browseKey=%s text=%s type="artist"/>' % (qa("ART:%d" % i), qa(a["a"])) for i, a in enumerate(ALBUMS))
    if k.startswith("ART:"):
        return '<browse serviceName="Library">%s</browse>' % aitem(int(k[4:]))
    if k.startswith("SEC:") or k.startswith("NEXT:"):   # sections paged 3 at a time (exercises nextKey)
        if k.startswith("SEC:"): c, off = k[4:], 0
        else: _, c, off = k.split(":", 2); off = int(off)
        idx = [i for i, a in enumerate(ALBUMS) if sect(a["n"]) == c][off:]
        if c == "L" and LOOP[0]: return '<browse serviceName="Library" nextKey="NEXT:L:0">%s</browse>' % "".join(aitem(i) for i in idx[:3])
        nk = (' nextKey=%s' % qa("NEXT:%s:%d" % (c, off + 3))) if len(idx) > 3 else ""
        return '<browse serviceName="Library"%s>%s</browse>' % (nk, "".join(aitem(i) for i in idx[:3]))
    if k.startswith("ALB:"):
        i = int(k[4:]); a = ALBUMS[i]
        return '<browse serviceName=%s>%s</browse>' % (qa(a["n"]), "".join(
            '<item text=%s type="track" playURL=%s contextMenuKey=%s/>' % (qa(t), qa("/Add?playnow=1&file=" + up.quote(tfile(i, j))), qa("CMT:%d:%d" % (i, j)))
            for j, t in enumerate(a["tracks"])))
    if k.startswith("CMA:"):
        return '<browse type="contextMenu"><item actionURL="/Add?playnow=-1&amp;where=last&amp;album=%d" type="addAll-last" text="Add all"/></browse>' % int(k[4:])
    if k.startswith("CMT:"):
        _, i, j = k.split(":")
        return '<browse type="contextMenu"><item actionURL="/Add?playnow=-1&amp;where=last&amp;file=%s" type="add-last" text="Add last"/></browse>' % escape(up.quote(tfile(int(i), int(j))))
    if k == "BluOS:":   # saved playlists, shaped like the real player's Browse (playURL + contextMenuKey per playlist)
        return '<browse serviceName="BluOS" type="playlists">%s</browse>' % "".join(
            '<item browseKey=%s contextMenuKey=%s playURL=%s text=%s type="playlist"/>' % (qa("BluOS:MG/BluOS-Playlist?playlist=" + up.quote(n)),
                qa("BluOS:CM/BluOS-Playlist?playlist=" + up.quote(n)), qa("/Load?service=BluOS&name=" + up.quote(n)), qa(n))
            for n in sorted(SAVED))
    if k.startswith("BluOS:CM/BluOS-Playlist?playlist="):   # same entries as the real player's menu
        n = up.quote(up.unquote(k.split("=", 1)[1]))
        return ('<browse serviceName="BluOS" type="contextMenu">'
                '<item actionURL=%s text="Play now" type="add-now"/><item actionURL=%s text="Add last" type="add-last"/>'
                '<item actionURL=%s text="Delete" type="delete"/></browse>' % (qa("/Add?clear=0&playlist=%s&playnow=1&service=BluOS&shuffle=0" % n),
                qa("/Add?playlist=%s&playnow=-1&service=BluOS&where=last" % n), qa("/Delete?name=%s&service=BluOS" % n)))
    return '<browse serviceName="?"></browse>'

SPORT = int(os.environ.get("FAKE_SETTINGS_PORT", PORT + 1)); WPORT = int(os.environ.get("FAKE_WEB_PORT", PORT + 2))
SHARES = ["\\\\10.0.0.5\\Media\\Music", "\\\\nas.example\\Rock & Roll"]
NS = {"redirect": 0, "user": "", "pwlen": -1, "addurl": "/cp/AddShare", "fail": 0}
SHARE_STYLE = ("<style>\n.heading{font-weight:600;margin:0 0 8px 0;}\n#configshareform{font-family:inherit;color:inherit;}\n"
               "#configshareform input[type=checkbox]{width:18px;height:18px;accent-color:#4a9eff;margin:0;flex:0 0 auto;cursor:pointer;}\n"
               "#configshareform label{cursor:pointer;flex:1;overflow-wrap:break-word;}\n</style>")
def share_html():
    rows = ""
    for i, sp in enumerate(SHARES):
        host, _, rest = sp[2:].partition("\\")
        rows += '<div class="row"><input name="%s" id="checkbox%d" type="checkbox" /><label for="checkbox%d">%s on %s (%s)</label></div>' % (
            escape(sp, {'"': "&quot;"}), i + 1, i + 1, escape(rest), escape(host), escape(sp))
    return SHARE_STYLE + ('<form id="configshareform" method="POST" action="http://127.0.0.1:%d/findremoveshares"><fieldset>%s</fieldset>'
                          '<input type="submit" name="remove" value="Remove selected shares" /></form>') % (WPORT, rows)
def settings(i):
    if i == "networkShares":
        return ('<settings pageId="networkShares" schemaVersion="28"><menuGroup id="networkShares" displayName="Network Shares" refresh="true">'
                '<setting id="shares" name="shares" displayName="Current music shares" class="html" value="%s" readonly="true"></setting>'
                '<menuGroup id="addShare" displayName="Add shares" url="%s" class="form" buttonText="Add share" notification="Share added" closeOnInvoke="true"></menuGroup>'
                '</menuGroup></settings>') % (escape(share_html(), {'"': "&#34;", "\n": "&#xA;"}), escape(NS["addurl"]))
    if i == "addShare":
        return ('<settings pageId="addShare" schemaVersion="28"><menuGroup id="addShare" displayName="Add shares" url="/cp/AddShare" class="form" buttonText="Add share" notification="Share added" closeOnInvoke="true">'
                '<setting id="sharename" name="sharename" displayName="Enter share name (as \\\\ComputerName\\share)" class="text" pattern="^\\\\\\\\(.*?)\\\\(.*)$" '
                'patternError="Share URL must be in the form \\\\computer\\share" requiredError="This field is required." required="true"></setting>'
                '<setting id="username" name="username" displayName="User name (if required)" class="text"></setting>'
                '<setting id="password" name="password" displayName="Password (if required)" class="text" style="password"></setting></menuGroup></settings>').replace('url="/cp/AddShare"', 'url="%s"' % escape(NS["addurl"]), 1)
    if i == "library":
        return ('<settings pageId="library" schemaVersion="28"><menuGroup id="library" displayName="Music library">'
                '<setting id="sharecfg" displayName="Network shares" description=%s><webview url="http://127.0.0.1:%d/sharecfg?noheader=1"></webview></setting>'
                '<setting id="reindex" name="reindex" displayName="Reindex music collection" url="/Reindex" class="button"></setting></menuGroup></settings>') % (
                qa(", ".join(sp.replace("\\", "/") for sp in SHARES)), WPORT)
    return '<error><detail>unknown settings page</detail></error>'
def add_share(form):
    sn = form.get("sharename", ""); NS["user"] = form.get("username", ""); NS["pwlen"] = len(form.get("password", ""))
    if not re.match(r"^\\\\(.*?)\\(.*)$", sn): return "<error><message>Share URL must be in the form \\\\computer\\share</message></error>"
    if any(x.lower() == sn.lower() for x in SHARES): return "<error><message>Share already exists</message></error>"
    if NS["fail"]: NS["fail"] = 0; return "<error><message>Addshare failed</message></error>"
    SHARES.append(sn); return "<success/>"

def ytm_song(fn):
    t = YTM_TITLES.get(fn)
    if t: return dict(t=t[0], a=t[1], b=t[2], f=fn)
    return dict(t=(fn or "?").rsplit("/", 1)[-1], a="YouTube Music", b="", f=fn or "")
def qget(qs, k, d=None): return qs.get(k, [d])[0]
def apply_add(qs):
    g = lambda k, d=None: qget(qs, k, d)
    if "file" in qs:
        f = g("file") or ""
        if f.startswith("YTM:"): Q.append(ytm_song(f))
        else: Q.append(dict(t=os.path.splitext(os.path.basename(f))[0], a="Added Artist", b="Added Album", f=f))
    elif "album" in qs:
        i = int(g("album"))
        for j, t in enumerate(ALBUMS[i]["tracks"]): Q.append(dict(t=t, a=ALBUMS[i]["a"], b=ALBUMS[i]["n"], f=tfile(i, j)))
    elif g("albumid"):
        if g("service") == "Qobuz":
            Q.append(dict(t="Example Album", a="Test Artist", b="Album", f="Qobuz:album/" + (g("albumid") or "")))
        else:
            Q.append(dict(t="тихий океан 2025", a="неаринаменя", b="Album", f="YTM:tracks/ie1mal-mjus"))
    if g("playnow") == "1" and Q: S["song"] = len(Q) - 1; S["state"] = "play"; setpos(0)
    S["pid"] += 1; bump()
def apply_load(qs):
    g = lambda k, d=None: qget(qs, k, d)
    if g("service") == "YTM":
        Q[:] = [dict(t=g("name") or "Mix", a="YouTube Music", b="Mix", f="YTM:mix:" + (g("id") or ""))]
    else:
        Q[:] = [dict(q) for q in SAVED.get(g("name"), [])]
    S["song"] = 0 if Q else -1; S["state"] = "play" if Q else "stop"; setpos(0)
    S["pid"] += 1; bump()
def prf_target(query):
    """Value of the real u= parameter (at the start, or after &). The rest of the raw query, unquoted once.
    A client that appends &where= / &clear= leaves those inside this value; a query split on & would drop them."""
    s = query or ""; pos = 0
    while True:
        j = s.find("u=", pos)
        if j < 0: return ""
        if j == 0 or s[j - 1] == "&": return up.unquote(s[j + 2:])
        pos = j + 2
def ytm_set_filter(c):
    c = c or ""
    if "podcast" in c: YTM["filter"] = "podcast"
    elif "@all" in c or c.endswith("~all"): YTM["filter"] = "all"   # do not treat the "all" inside "music" as All
    else: YTM["filter"] = "music"
def ytm_chip(text, key, sel):
    return ('<item text=%s%s><action type="player-link" URI="/ui/action?Cfilter=%s" refreshScreen="true"/></item>'
            % (qa(text), ' selected="true"' if sel else "", key))
def ytm_home():
    # Live 4.18.26 home: two <list id="YTM-">, no <row>s. Library has no action; shelves browse /ui/BrowseObjects.
    va = "/ui/BrowseObjects?type=BrowseMenu&amp;service=YTM&amp;title=Speed+dial&amp;url=/RadioBrowse?url=musicSections/opaque"
    mix = "/ui/BrowseObjects?type=BrowseMenu&amp;service=YTM&amp;title=Mixed+for+you&amp;url=/RadioBrowse?url=musicSections/opaque2"
    return (
        '<screen id="screen-YTM" service="YTM" navigationTitle="YouTube Music">'
        '<list id="YTM-"><item title="Library"></item></list>'
        '<list id="YTM-">'
        '<item title="Speed dial"><action type="browse" resultType="screen" URI="%s"/></item>'
        '<item title="Mixed for you"><action type="browse" resultType="screen" URI="%s"/></item>'
        '</list></screen>'
    ) % (va, mix)
VIEWALL = ('<screen id="screen-YTM-Objects" service="YTM" navigationTitle="Speed dial"><list>'
           '<item title="Tatry we mgle" duration="3:50"><action type="player-link" URI="/Add?playnow=1&amp;file=YTM:tracks/DYrByNjvhXQ"/></item>'
           '<item title="Extra track" duration="1:00"><action type="player-link" URI="/Add?playnow=1&amp;file=YTM:tracks/EXTRA123456"/></item>'
           '<item title="Quiet Ocean" subTitle="an artist" subSubTitle="1 song">'
           '<action type="context-browse" resultType="Album" service="YTM" URI="/Albums?service=YTM&amp;albumid=releases/OLAK"/></item>'
           '<item title="Refleksjon og sjelefred" subTitle="A mix of songs">'
           '<action type="context-browse" resultType="Playlist" service="YTM" URI="/Playlists?service=YTM&amp;playlist=Refleksjon&amp;playlistid=YTM:mix:playlists/RD1"/></item>'
           '</list></screen>')
FAV = ('<screen id="screen-YTM-Favourites" service="YTM" navigationTitle="Library"><row id="liked" title="Liked songs"><list>'
       '<item title="Liked song" duration="3:00"><action type="player-link" URI="/Add?playnow=1&amp;file=YTM:tracks/LIKED123456"/></item>'
       '</list></row></screen>')
ALBUM = ('<screen id="screen-YTM-Album" service="YTM" navigationTitle="YouTube Music">'
         '<header title="Quiet Ocean" subTitle="an artist" subSubTitle="Single - 3:55">'
         '<button text="Play all"><action type="player-link" URI="/Add?playnow=1&amp;service=YTM&amp;albumid=releases/OLAK&amp;shuffle=0"/></button>'
         '<button text="Shuffle"><action type="player-link" URI="/Add?albumid=releases/OLAK&amp;playnow=1&amp;service=YTM&amp;shuffle=1&amp;where=nextAlbum"/></button>'
         '</header><list><item track="1" title="тихий океан 2025" duration="3:55">'
         '<action type="player-link" URI="/Add?playnow=1&amp;file=YTM:tracks/ie1mal-mjus"/></item></list></screen>')
QOBUZ = ('<screen id="screen-Qobuz" service="Qobuz" navigationTitle="Qobuz">'
         '<row id="Qobuz-0" title="New Albums" scrollable="true">'
         '<action type="browse" URI="/ui/BrowseObjects?service=Qobuz&amp;title=New+Albums&amp;type=Album&amp;url=%2FAlbums%3Fservice%3DQobuz" resultType="screen"/>'
         '<menuAction text="View All"><action type="browse" URI="/ui/BrowseObjects?service=Qobuz&amp;title=New+Albums&amp;type=Album&amp;url=%2FAlbums%3Fservice%3DQobuz" resultType="screen"/></menuAction>'
         '<largeThumbnail title="Example Album" subTitle="Test Artist">'
         '<action type="context-browse" URI="/Albums?service=Qobuz&amp;albumid=album001" resultType="Album" title="Example Album" service="Qobuz"/>'
         '<playAction type="player-link" URI="/Add?playnow=1&amp;service=Qobuz&amp;albumid=album001"/>'
         '</largeThumbnail></row>'
         '<row title="Favourites"><action type="browse" URI="/ui/browseMenuGroup?menuGroupId=Qobuz-Favourites&amp;service=Qobuz&amp;title=Favourites" resultType="screen"/></row>'
         '</screen>')
QOBUZ_OBJECTS = ('<screen id="screen-Qobuz-Objects" service="Qobuz" navigationTitle="New Albums"><list>'
                 '<item title="Example Album" subTitle="Test Artist">'
                 '<action type="context-browse" resultType="Album" service="Qobuz" URI="/Albums?service=Qobuz&amp;albumid=album001"/></item>'
                 '</list></screen>')
QOBUZ_ALBUM = ('<screen id="screen-Qobuz-Album" service="Qobuz" navigationTitle="Qobuz">'
               '<header title="Example Album" subTitle="Test Artist">'
               '<button text="Play all"><action type="player-link" URI="/Add?playnow=1&amp;service=Qobuz&amp;albumid=album001&amp;shuffle=0"/></button>'
               '<button text="Shuffle"><action type="player-link" URI="/Add?playnow=1&amp;service=Qobuz&amp;albumid=album001&amp;shuffle=1"/></button>'
               '</header><list><item track="1" title="Example Song" duration="3:00">'
               '<action type="player-link" URI="/Add?playnow=1&amp;file=Qobuz:tracks/song001"/></item></list></screen>')
TUNEIN = ('<screen id="screen-TuneIn" service="TuneIn" navigationTitle="TuneIn"><list id="TuneIn">'
          '<item title="For You"><action type="browse" resultType="screen" URI="/ui/BrowseObjects?type=BrowseMenu&amp;service=TuneIn&amp;title=For+You&amp;url=presets"/></item>'
          '<item title="Favorites"><action type="browse" resultType="screen" URI="/ui/BrowseObjects?type=BrowseMenu&amp;service=TuneIn&amp;title=Favorites&amp;url=presets"/></item>'
          '</list></screen>')
TUNEIN_OBJECTS = ('<screen id="screen-TuneIn-Objects" service="TuneIn" navigationTitle="For You"><list>'
                  '<item title="Example Station"><action type="player-link" URI="/Play?url=TuneIn:s1&amp;title1=Example+Station"/></item>'
                  '</list></screen>')
AIRABLE = ('<screen id="screen-Airable" service="Airable" navigationTitle="Radio"><list id="Airable">'
           '<item title="Most popular stations"><action type="browse" resultType="screen" URI="/ui/BrowseObjects?type=BrowseMenu&amp;service=Airable&amp;title=Most+popular+stations&amp;url=popular"/></item>'
           '</list></screen>')
AIRABLE_OBJECTS = ('<screen id="screen-Airable-Objects" service="Airable" navigationTitle="Most popular stations"><list>'
                   '<item title="Example Radio"><action type="player-link" URI="/Play?url=Airable:station1&amp;title1=Example+Radio"/></item>'
                   '</list></screen>')
RADIOPARADISE = ('<screen id="screen-RadioParadise" service="RadioParadise" navigationTitle="Radio Paradise"><list id="RadioParadise-20">'
                 '<item title="The Main Mix"><action type="player-link" URI="/Play?url=RadioParadise:/0:20/The+Main+Mix&amp;title1=The+Main+Mix"/></item>'
                 '<item title="Mellow Mix"><action type="player-link" URI="/Play?url=RadioParadise:/1:20/Mellow+Mix&amp;title1=Mellow+Mix"/></item>'
                 '</list></screen>')
PLAYLIST = ('<screen id="screen-YTM-Playlist" service="YTM" navigationTitle="YouTube Music">'
            '<header title="Refleksjon og sjelefred" subTitle="A mix of songs">'
            '<button text="Play all"><action type="player-link" URI="/Load?service=YTM&amp;name=Refleksjon&amp;id=YTM:mix:playlists/RD1"/></button>'
            '<button text="Shuffle"><action type="player-link" URI="/Load?service=YTM&amp;name=Refleksjon&amp;id=YTM:mix:playlists/RD1&amp;shuffle=1"/></button>'
            '</header><list><item track="1" title="Mix track" duration="3:00">'
            '<action type="player-link" URI="/Add?playnow=1&amp;file=YTM:tracks/MIXTRACK001"/></item></list></screen>')

LOOP = [0]
GRP = set()   # (ip, port) of grouped players (AddSlave/RemoveSlave)
class H(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"
    def log_message(self, *a): pass
    def do_GET(self):
        if LOG: LOG.write(self.path + "\n"); LOG.flush()
        if LAT: time.sleep(LAT)
        u = up.urlparse(self.path); p = u.path; qs = up.parse_qs(u.query, keep_blank_values=True)
        g = lambda k, d=None: qs.get(k, [d])[0]
        x = ""
        if p.startswith("/ui/"):
            h = self.headers; ui = h.get("x-sovi-ui-schema-version") or ""
            import base64
            try: cx = base64.b64decode(h.get("x-sovi-ui-context") or "").decode()
            except Exception: cx = ""
            UIH[p] = "" if not ui else "schema=%s;api=%s;tz=%s;ctx=%s" % (ui, h.get("x-sovi-schema-version"), h.get("x-sovi-tz"), cx)
        role = self.server.server_port
        if role == SPORT:
            if p == "/Settings": return self.reply(settings(g("id", "")))
            return self.reply("", 404)
        if role == WPORT:
            if p == "/sharecfg": return self.redirect(302, "/settings/library/networkShares?noheader=1")
            if p == "/services":
                return self.reply('<html><title>Music Services</title><body>Music Services</body></html>')
            if p == "/credentials":
                html = ('<html><title>YouTube Music Authorization</title><form action="/credentials" method="POST">'
                        '<input type="hidden" name="service" value="YTM">'
                        '<input type="submit" name="login" value="Login"/></form></html>')
                b = html.encode(); self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b); return
            if p == "/fake-google":
                b = b"mock google sign-in"; self.send_response(200)
                self.send_header("Content-Type", "text/plain"); self.send_header("Content-Length", str(len(b)))
                self.end_headers(); self.wfile.write(b); return
            return self.reply("", 404)
        if p == "/Settings": return self.redirect(301, "http://127.0.0.1:%d%s" % (SPORT, self.path))
        if p == "/SyncStatus": x = '<SyncStatus name="Fake Player" modelName="FAKE">%s</SyncStatus>' % "".join('<slave id="%s" port="%s"/>' % s for s in sorted(GRP))
        elif p in ("/AddSlave", "/RemoveSlave"):
            (GRP.add if p == "/AddSlave" else GRP.discard)((g("slave"), g("port", "11000"))); x = '<addSlave/>'
        elif p == "/Status":
            tmo = float(g("timeout", "0")); et = g("etag"); end = time.time() + tmo
            while et and tmo:
                with COND:
                    if etag(core()) != et or time.time() >= end: break
                    COND.wait(min(0.2, max(0.01, end - time.time())))
            c = core(); x = '<status etag="%s">%s<secs>%d</secs></status>' % (etag(c), c, secs())
        elif p == "/_x":
            if "resetq" in qs: Q[:] = make_queue(int(g("resetq"))); S["pid"] += 1; DELLOG.clear()
            if "song" in qs: S["song"] = int(g("song")); setpos(0)
            if "state" in qs: setpos(secs()); S["state"] = g("state")
            if "vol" in qs: S["vol"] = int(g("vol")); S["db"] = S["vol"] - 80
            if "mutelag" in qs: MLAG["lag"] = float(g("mutelag"))
            if "truemute" in qs: x = "<mute>%d</mute>" % S["mute"]
            if "bigsec" in qs:
                for j in range(int(g("bigsec"))): ALBUMS.append(dict(n="Pzz %04d" % (j + 1), a="Big Artist", tracks=["01 Big %d" % (j + 1)]))
            if "loopsec" in qs: LOOP[0] = int(g("loopsec"))
            if "fixed" in qs: S["fixed"] = int(g("fixed"))
            if "sleep" in qs: S["sleep"] = int(g("sleep"))
            if "sleepend" in qs:
                S["sleep"] = 0
                if g("sleepend") == "pause":
                    def fw_pause():
                        if S["state"] == "play": setpos(secs()); S["state"] = "pause"
                        bump()
                    threading.Timer(float(g("delay", "0")), fw_pause).start()
            if "shares" in qs: SHARES[:] = [x for x in g("shares").split("|") if x]
            if "shareredirect" in qs: NS["redirect"] = int(g("shareredirect"))
            if "addurl" in qs: NS["addurl"] = {"main": "http://127.0.0.1:%d/cp/AddShare" % PORT, "settings": "http://127.0.0.1:%d/cp/AddShare" % SPORT}.get(g("addurl"), "/cp/AddShare")
            if "addsharefail" in qs: NS["fail"] = int(g("addsharefail"))
            if "creds" in qs: x = '<creds user=%s pwlen="%d"/>' % (qa(NS["user"]), NS["pwlen"])
            if "dellog" in qs: x = "<dellog>%s</dellog>" % "".join('<id id="%d"/>' % i for i in DELLOG)
            if "live" in qs: EXTRA["live"] = 1 if g("live") != "0" else 0
            if "cancel" in qs: EXTRA["cancel"] = int(g("cancel"))
            if "searchlag" in qs: EXTRA["lag"] = float(g("searchlag"))
            if "more" in qs: EXTRA["more"] = 1 if g("more") != "0" else 0
            if "uih" in qs: x = "<uih>%s</uih>" % escape(UIH.get(g("uih"), ""))
            if "extra" in qs: EXTRA["on"] = 1 if g("extra") != "0" else 0
            if "manage" in qs: EXTRA["manage"] = g("manage")
            if "ytm" in qs: YTM["on"] = 1 if g("ytm") != "0" else 0
            if "oauth" in qs: OAUTH["href"] = g("oauth") or ""
            if "loved" in qs: x = "<loved>%s</loved>" % "".join("<id>%s</id>" % escape(i) for i in LOVED)
            bump(); x = x or "<ok/>"
        elif p == "/Reindex":
            if idxn() == 0: S["idx_t0"] = time.time(); S["idx_dur"] = float(os.environ.get("FAKE_IDX_SECS", "3"))
            x = "<indexing>%d</indexing>" % idxn()
        elif p == "/Playlist" and "length" in qs:   # real player: /Playlist?length=1 -> length and id only
            x = "<playlist><length>%d</length><id>%d</id></playlist>" % (len(Q), S["pid"])
        elif p == "/Playlist":
            x = '<playlist length="%d" id="%d">%s</playlist>' % (len(Q), S["pid"], "".join(
                '<song id="%d"><art>%s</art><alb>%s</alb><title>%s</title><fn>%s</fn></song>' % (i, escape(s["a"]), escape(s["b"]), escape(s["t"]), escape(s["f"]))
                for i, s in enumerate(Q)))
        elif p == "/Delete" and "name" in qs:   # delete a saved playlist (real player: /Delete?name=N&service=BluOS -> <deleted>N</deleted>)
            n = g("name", ""); SAVED.pop(n, None); x = "<deleted>%s</deleted>" % escape(n)
        elif p == "/Delete":
            i = int(g("id", "-1")); DELLOG.append(i)
            if 0 <= i < len(Q):
                del Q[i]; S["pid"] += 1
                if i < S["song"]: S["song"] -= 1
            bump(); x = "<deleted>%d</deleted>" % i
        elif p == "/Save":
            n = g("name", ""); SAVED[n] = [dict(q) for q in Q]; S["pid"] += 1; bump(); x = "<saved><entries>%d</entries></saved>" % len(Q)   # real player: queue id +1
        elif p == "/Playlists":
            x = '<playlists service="BluOS">%s</playlists>' % "".join("<name>%s</name>" % escape(n) for n in sorted(SAVED))
        elif p == "/Load":   # load a saved playlist, or a YTM mix: replaces the queue and plays it
            apply_load(qs); x = '<loaded service="%s"><entries>%d</entries></loaded>' % ("YTM" if g("service") == "YTM" else "BluOS", len(Q))
        elif p == "/Add":
            apply_add(qs); x = "<addsong/>"
        elif p == "/Play":
            if "url" in qs:
                Q[:] = [dict(t=g("title1") or g("url") or "Radio", a="Radio", b="", f=g("url") or "")]
                S["song"] = 0; S["state"] = "play"; setpos(0); S["pid"] += 1
            elif "seek" in qs: setpos(float(g("seek")))
            elif "id" in qs: S["song"] = int(g("id")); setpos(0)
            else: setpos(secs())
            S["state"] = "play"; bump(); x = "<state>play</state>"
        elif p == "/Clear": Q.clear(); S["pid"] += 1; S["song"] = -1; bump(); x = "<playlist/>"
        elif p == "/Browse": x = browse(g("key", "LocalMusic:"), g("q", ""))
        elif p == "/Volume" and "mute" not in qs:
            if S["fixed"]: pass
            elif "level" in qs: S["vol"] = max(0, min(100, int(g("level")))); S["db"] = S["vol"] - 80
            elif "db" in qs: S["db"] = max(-80, min(0, S["db"] + int(g("db")))); S["vol"] = S["db"] + 80
            bump(); x = '<volume db="%d">%d</volume>' % (S["db"], -1 if S["fixed"] else S["vol"])
        elif p == "/Volume" and "mute" in qs:   # real player: level kept, reply db="-100" mute="1" muteDb=..
            MLAG["old"] = smute(); MLAG["t"] = time.time(); S["mute"] = int(g("mute")); bump()
            x = ('<volume db="-100" mute="1" muteVolume="%d" muteDb="%d">0</volume>' % (S["vol"], S["db"])) if S["mute"] else ('<volume db="%d" mute="0">%d</volume>' % (S["db"], S["vol"]))
        elif p == "/Stop": setpos(0); S["state"] = "stop"; bump(); x = "<state>stop</state>"
        elif p == "/Sleep":
            S["sleep"] = SLEEPS[(SLEEPS.index(S["sleep"]) + 1) % len(SLEEPS)]; bump(); x = "<sleep>%s</sleep>" % (S["sleep"] or "")
        elif p == "/Move":   # 0-based song ids, as on the real player (verified: Move?old=0&new=1 swapped rows 0 and 1, playlist id +1)
            o, n = int(g("old")), int(g("new")); Q.insert(n, Q.pop(o)); S["pid"] += 1
            if S["song"] == o: S["song"] = n
            elif o < S["song"] <= n: S["song"] -= 1
            elif n <= S["song"] < o: S["song"] += 1
            bump(); x = "<moved>moved</moved>"
        elif p == "/Presets": x = '<presets prid="0">%s</presets>' % "".join('<preset id="%d" name=%s url="x"/>' % (q["id"], qa(q["name"])) for q in PRESETS)
        elif p == "/Preset":
            q = [q for q in PRESETS if q["id"] == int(g("id", "0"))]
            if q: Q[:] = [dict(t=q[0]["name"], a="Preset", b="Radio", f="")]; S["pid"] += 1; S["song"] = 0; S["state"] = "play"; setpos(0)
            bump(); x = "<state>play</state>"
        elif p in ("/Shuffle", "/Repeat"):
            k = p[1:].lower(); S[k] = int(g("state", "0")); bump(); x = '<playlist shuffle="%d" repeat="%d"/>' % (S["shuffle"], S["repeat"])
        elif p == "/Pause":
            setpos(secs())
            if g("toggle") == "1": S["state"] = "pause" if S["state"] == "play" else "play"
            elif S["state"] == "play": S["state"] = "pause"   # plain /Pause only pauses
            bump(); x = "<state>%s</state>" % S["state"]
        elif p == "/Skip":
            if Q: S["song"] = (S["song"] + 1) % len(Q)
            setpos(0); bump(); x = "<id>%d</id>" % S["song"]
        elif p == "/Back": setpos(0); bump(); x = "<id>%d</id>" % S["song"]
        elif p == "/Services":
            ytm = ('<service name="YTM" displayname="YouTube Music" type="CloudService">'
                   '<menu><search prompt="Search YouTube Music..." parameterName="expr">'
                   '<menuGroup><menuEntry displayName="Top Results"><browseRequest url="/RadioBrowse"/></menuEntry></menuGroup>'
                   '</search></menu></service>') if YTM["on"] else ""
            url = ("sovi://redirect?href=https%%3A%%2F%%2Fexample.com" if EXTRA["manage"] == "sovi"
                   else "/redirectToCp?href=%%2Fservices%%3Fnoheader%%3D1%%26schemaVersion%%3D35")
            extra = ('<service name="Spotify" displayname="Spotify" type="CloudService"/>'
                     '<service name="Tidal" displayname="Tidal" type="CloudService">'
                     '<search prompt="Search Tidal..." parameterName="expr"><browseRequest url="/Search"/></search></service>') if EXTRA["on"] else ""
            x = ('<services schemaVersion="36" url="' + url + '">'
                 '<service name="BluOS" displayname="BluOS" type="BluOSPlaylists"/>'
                 '<service name="Capture" displayname="Capture" type="AudioInputs"/>'
                 '<service name="Alarms" displayname="Alarms" type="Alarms"/>'
                 '<service name="LocalMusic" displayname="Library" type="LocalMusic">'
                 '<search prompt="Search..." parameterName="expr"><browseRequest url="/library/v1/Search"/></search></service>'
                 '<service name="TuneIn" displayname="TuneIn" type="RadioService">'
                 '<search prompt="Search stations, shows, podcasts" parameterName="expr"><browseRequest url="/RadioBrowse"/></search></service>'
                 '<service name="Qobuz" displayname="Qobuz" type="CloudService">'
                 '<search prompt="Search Qobuz..." parameterName="expr"><menuGroup></menuGroup><browseRequest url="/Search"/></search></service>'
                 '<service name="Airable" displayname="Radio" type="RadioService">'
                 '<search prompt="Search stations and podcasts" parameterName="expr"><menuGroup></menuGroup></search></service>'
                 '<service name="RadioParadise" displayname="Radio Paradise" type="RadioService"/>'
                 '%s%s</services>') % (extra, ytm)
        elif p == "/ui/browseMenuGroup":
            svc = g("service")
            if svc == "YTM" and EXTRA["live"] and g("menuGroupId") != "YTM-Favourites":
                x = fx("ytm-home-live.xml") if UIH.get(p) else ytm_home()
            elif svc == "YTM": x = FAV if g("menuGroupId") == "YTM-Favourites" else ytm_home()
            elif svc == "Qobuz": x = QOBUZ
            elif svc == "TuneIn": x = TUNEIN
            elif svc == "Airable": x = AIRABLE
            elif svc == "RadioParadise": x = RADIOPARADISE
            else: x = '<error><detail>service not available</detail></error>'
        elif p == "/ui/browseContext":
            typ = (g("type") or "").lower()
            if typ == "playlist": x = PLAYLIST
            elif g("service") == "Qobuz": x = QOBUZ_ALBUM
            else: x = ALBUM
        elif p == "/ui/BrowseObjects":
            svc = g("service")
            if svc == "Qobuz": x = QOBUZ_OBJECTS
            elif svc == "TuneIn": x = TUNEIN_OBJECTS
            elif svc == "Airable": x = AIRABLE_OBJECTS
            elif svc == "YTM" and EXTRA["live"] and "musicSections" in (g("url") or ""): x = fx("ytm-section-live.xml")
            else: x = VIEWALL
        elif p == "/ui/Search":
            if not EXTRA["live"]: return self.reply("", 404)
            fs = g("forService")
            if fs is None: x = fx("ui-search-live.xml")
            elif g("q") is None: x = fx("ui-search-live.xml")
            else:
                if EXTRA["lag"]: time.sleep(EXTRA["lag"])
                if EXTRA["cancel"] > 0:
                    EXTRA["cancel"] -= 1
                    x = '<screen id="screen-YTM-Search" service="YTM"><infoPanel><title>Search</title><message>rpc error: context canceled</message></infoPanel></screen>'
                elif fs == "YTM":
                    x = fx("ytm-search-live.xml")
                    if EXTRA["more"]:
                        x = x.replace("<list title=\"Songs\">", "<list title=\"Songs\">\n    <nextLink>/ui/more?page=2</nextLink>", 1)
                elif fs == "Qobuz":
                    x = ('<screen id="screen-Qobuz-Search" service="Qobuz">'
                         '<list title="Songs"><item title="Example Qobuz Song" subTitle="Test Artist" duration="2:01"><action type="player-link" URI="/Add?playnow=1&amp;file=Qobuz:track1"/></item></list>'
                         '<list title="Albums"><item title="Example Qobuz Album" subTitle="Test Artist"><action type="browse" URI="/ui/browseContext?service=Qobuz&amp;title=Example&amp;type=Album&amp;url=%2FAlbums%3Fservice%3DQobuz%26albumid%3Dq1"/></item></list></screen>')
                else: x = '<screen id="screen-%s-Search" service="%s"></screen>' % (fs, fs)
        elif p == "/ui/more":
            x = ('<list><item title="Example Song 6" subTitle="Example Artist 1" duration="3:16"><action type="player-link" URI="/ui/prf?u=%2FAdd%3Fplaynow%3D1%26file%3DYTM%253Atracks%252Ftrack906"/></item>'
                 '<item title="Example Song 7" subTitle="Example Artist 1" duration="3:17"><action type="player-link" URI="/ui/prf?u=%2FAdd%3Fplaynow%3D1%26file%3DYTM%253Atracks%252Ftrack907"/></item></list>')
        elif p == "/Albums" and g("service") in ("YTM", "Qobuz"):
            x = '<albums service="%s"><album title="Example"/></albums>' % g("service")
        elif p == "/ui/action":
            ytm_set_filter(g("Cfilter")); x = "<ok/>"
        elif p == "/ui/prf":
            iu = up.urlparse(prf_target(u.query))
            iqs = up.parse_qs(iu.query, keep_blank_values=True)
            if iu.path == "/Add": apply_add(iqs); x = "<addsong/>"
            elif iu.path == "/Load": apply_load(iqs); x = "<loaded><entries>%d</entries></loaded>" % len(Q)
            else: x = "<ok/>"
        elif p == "/RadioBrowse":
            svc, expr = g("service") or "", (g("expr") or "").lower()
            if svc == "YTM":
                if "tatry" in expr:
                    x = ('<radiotime service="YTM"><item text="Tatry we mgle" type="audio" subtext="Speed dial" '
                         'filename="YTM:tracks/DYrByNjvhXQ"/></radiotime>')
                else:
                    x = '<radiotime service="YTM"></radiotime>'
            elif svc == "TuneIn":
                if expr:
                    x = ('<radiotime service="TuneIn">'
                         '<item text="Stations" type="link" URL="https%3A%2F%2Fexample.invalid%2Fstations"/>'
                         '<item text="News Radio" type="audio" URL="TuneIn%3As1" subtext="Example"/></radiotime>')
                else:
                    x = '<radiotime service="TuneIn"></radiotime>'
            elif svc == "Airable":
                x = ('<radiotime service="Airable"><item text="Stations" type="link" URL="https%3A%2F%2Fexample.invalid%2Fjazz" key="stations"/>'
                     '<item text="Jazz Radio" type="audio" URL="Airable%3Astation1"/></radiotime>')
            else:
                x = '<radiotime service="%s"></radiotime>' % escape(svc)
        elif p == "/Search":
            # Live firmware 4.18.26 answers 404 here for Qobuz, Airable and YTM.
            self.reply("404 page not found\n", 404); return
        elif p == "/Action" and g("service") == "YTM" and "love" in qs:
            LOVED.append(g("love") or ""); x = "<action><message>Saved to liked songs</message></action>"
        else:
            self.send_response(404); self.end_headers(); return
        b = ('<?xml version="1.0" encoding="UTF-8"?>' + x).encode()
        self.send_response(200); self.send_header("Content-Type", "text/xml"); self.send_header("Content-Length", str(len(b))); self.end_headers()
        self.wfile.write(b)

    def reply(self, x, code=200):
        b = (('<?xml version="1.0" encoding="UTF-8"?>' + x) if x else "").encode()
        self.send_response(code); self.send_header("Content-Type", "text/xml"); self.send_header("Content-Length", str(len(b))); self.end_headers()
        self.wfile.write(b)
    def redirect(self, code, loc):
        self.send_response(code); self.send_header("Location", loc); self.send_header("Content-Length", "0"); self.end_headers()
    def do_POST(self):
        if LOG: LOG.write("POST " + up.urlparse(self.path).path + "\n"); LOG.flush()
        n = int(self.headers.get("Content-Length", "0")); body = self.rfile.read(n).decode("utf-8", "replace")
        if self.headers.get("Content-Type", "").split(";")[0].strip() != "application/x-www-form-urlencoded": return self.reply("<error><detail>bad content type</detail></error>", 400)
        form = dict(up.parse_qsl(body, keep_blank_values=True)); p = up.urlparse(self.path).path; role = self.server.server_port
        if role == PORT and p == "/cp/AddShare" and NS["redirect"]: NS["redirect"] = 0; return self.redirect(307, "/cp/AddShare2")
        if role == PORT and p in ("/cp/AddShare", "/cp/AddShare2"): return self.reply(add_share(form))
        if role == WPORT and p == "/findremoveshares":
            if form.get("remove") != "Remove selected shares": return self.reply("<error><detail>no remove button</detail></error>")
            gone = [k for k, v in form.items() if v == "on"]
            SHARES[:] = [x for x in SHARES if x not in gone]
            return self.redirect(302, "/sharecfg?noheader=1")
        if role == WPORT and p == "/credentials" and form.get("login") == "Login" and form.get("service") == "YTM":
            href = OAUTH["href"] or "https://accounts.google.com/o/oauth2/v2/auth?client_id=fake"
            loc = "sovi://redirect?href=%s&external=1" % up.quote(href, safe="")
            return self.redirect(303, loc)
        return self.reply("", 404)

class T(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True; allow_reuse_address = True

if __name__ == "__main__":
    for port in (SPORT, WPORT): threading.Thread(target=T(("127.0.0.1", port), H).serve_forever, daemon=True).start()
    T(("127.0.0.1", PORT), H).serve_forever()
