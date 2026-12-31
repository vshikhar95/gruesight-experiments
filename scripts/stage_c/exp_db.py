"""The Python opener for the experiments database (`$PLAYTRACE_WORKSPACE/experiments.db`, stdlib only).
`init_db` creates the database from `schema/experiments.sql`; `connect` opens an existing `experiments.db`
and refuses anything it does not know. Core run records live separately in `playtrace.db` (owned by `playtrace`)."""
import contextlib, ctypes, os, sqlite3, sys
from pathlib import Path

DB_FILE = "experiments.db"
APPLICATION_ID = 0x5054_5245   # "PTRE" (distinct from playtrace.db's "PTRW")
SCHEMA_VERSION = 1
SCHEMA_PATH = Path(__file__).resolve().parents[2] / "schema" / "experiments.sql"
MIN_SQLITE = (3, 51, 3)        # below this SQLite has a rare WAL corruption bug (sqlite.org/wal.html section 11)
BUSY_TIMEOUT_MS = 10_000
SYNCED_DIRS = ("Desktop", "Documents", "Library/Mobile Documents", "Library/CloudStorage", "Dropbox")
NETWORK_FS = ("nfs", "smbfs", "afpfs", "webdav", "macfuse")

# Called with every new connection, after the checks and settings. Tests install the layer authorizer here (D16).
CONNECT_HOOKS = []


class ExperimentError(Exception):
    pass


def sqlite_version():
    return sqlite3.sqlite_version_info


def workspace():
    """The realpath of PLAYTRACE_WORKSPACE (as `store::workspace()`); the directory itself may not exist."""
    v = os.environ.get("PLAYTRACE_WORKSPACE")
    if not v:
        raise ExperimentError("PLAYTRACE_WORKSPACE is not set: set it to a folder of its own outside synced folders (not under Desktop, Documents or Dropbox), then run `experiment.py init` (and `playtrace workspace init`) once to create the workspace databases there")
    return Path(os.path.realpath(os.path.join(os.getcwd(), v)))


def fs_type(path):
    """The filesystem type name of the deepest existing ancestor of path (macOS statfs); "" where unknown."""
    if sys.platform != "darwin":
        return ""

    class StatFs(ctypes.Structure):   # struct statfs, 64-bit inodes
        _fields_ = [("f_bsize", ctypes.c_uint32), ("f_iosize", ctypes.c_int32), ("f_blocks", ctypes.c_uint64), ("f_bfree", ctypes.c_uint64),
                    ("f_bavail", ctypes.c_uint64), ("f_files", ctypes.c_uint64), ("f_ffree", ctypes.c_uint64), ("f_fsid", ctypes.c_int32 * 2),
                    ("f_owner", ctypes.c_uint32), ("f_type", ctypes.c_uint32), ("f_flags", ctypes.c_uint32), ("f_fssubtype", ctypes.c_uint32),
                    ("f_fstypename", ctypes.c_char * 16), ("f_mntonname", ctypes.c_char * 1024), ("f_mntfromname", ctypes.c_char * 1024),
                    ("f_flags_ext", ctypes.c_uint32), ("f_reserved", ctypes.c_uint32 * 7)]
    probe = Path(path)
    while not probe.exists():
        probe = probe.parent
    libc = ctypes.CDLL(None, use_errno=True)
    st = StatFs()
    if libc.statfs(os.fsencode(probe), ctypes.byref(st)) != 0:
        raise ExperimentError("statfs %s: %s" % (probe, os.strerror(ctypes.get_errno())))
    return st.f_fstypename.decode()


def check_not_synced(real, home):
    """Refuse a path under a folder a sync tool copies, or on a network filesystem (the checks of `check_not_synced` in Rust)."""
    real = Path(real)
    for d in SYNCED_DIRS:
        d = Path(os.path.realpath(os.path.join(home, d)))
        if real == d or d in real.parents:
            raise ExperimentError("refusing %s: it is under %s, which a sync tool may copy mid-write; use a folder outside it" % (real, d))
    name = fs_type(real)
    if name in NETWORK_FS:
        raise ExperimentError("refusing %s: it is on a network filesystem (%s); SQLite's WAL needs one local host" % (real, name))


def _pragma(c, name):
    return c.execute("PRAGMA %s" % name).fetchone()[0]


def init_db(workspace_dir):
    """Create `$PLAYTRACE_WORKSPACE/experiments.db` from `schema/experiments.sql` (idempotent: validates if it already exists)."""
    if sqlite_version() < MIN_SQLITE:
        raise ExperimentError("SQLite %s is older than %s (WAL corruption bug); refusing to write" % (sqlite3.sqlite_version, ".".join(map(str, MIN_SQLITE))))
    real = Path(os.path.realpath(os.path.join(os.getcwd(), workspace_dir)))
    home = os.environ.get("HOME")
    if not home:
        raise ExperimentError("HOME is not set")
    check_not_synced(real, home)
    real.mkdir(parents=True, exist_ok=True)
    path = Path(os.path.realpath(real / DB_FILE))
    if path.parent != real:
        check_not_synced(path, home)
    if path.is_file():
        connect(real).close()
        return path
    c = sqlite3.connect(path, isolation_level=None, timeout=BUSY_TIMEOUT_MS / 1000)
    try:
        mode = c.execute("PRAGMA journal_mode=WAL").fetchone()[0]
        if mode != "wal":
            raise ExperimentError("could not set journal_mode=wal on %s (got %s)" % (path, mode))
        c.executescript(SCHEMA_PATH.read_text())
        c.execute("PRAGMA application_id=%d" % APPLICATION_ID)
        c.execute("PRAGMA user_version=%d" % SCHEMA_VERSION)
    except BaseException:
        c.close()
        if path.exists():
            path.unlink()
        raise
    c.close()
    return path


def connect(workspace_dir, readonly=False):
    """Open the existing experiments database. Never creates anything: a missing file is an error. Refuses synced folders, a database
    that is not a Playtrace experiments one, an unknown schema version, a journal mode other than WAL, and (for a writer) a SQLite below 3.51.3."""
    if not readonly and sqlite_version() < MIN_SQLITE:
        raise ExperimentError("SQLite %s is older than %s (WAL corruption bug); refusing to write" % (sqlite3.sqlite_version, ".".join(map(str, MIN_SQLITE))))
    real = Path(os.path.realpath(os.path.join(os.getcwd(), workspace_dir)))
    home = os.environ.get("HOME")
    if not home:
        raise ExperimentError("HOME is not set")
    check_not_synced(real, home)
    path = Path(os.path.realpath(real / DB_FILE))   # the file itself too: a symlinked experiments.db must not escape the folder rules
    if path.parent != real:
        check_not_synced(path, home)
    if not path.is_file():
        raise ExperimentError("no workspace database at %s (run `experiment.py init` first)" % path)
    c = sqlite3.connect("%s?mode=%s" % (path.as_uri(), "ro" if readonly else "rw"), uri=True, isolation_level=None, timeout=BUSY_TIMEOUT_MS / 1000)
    try:
        c.execute("PRAGMA busy_timeout=%d" % BUSY_TIMEOUT_MS)
        app, ver = _pragma(c, "application_id"), _pragma(c, "user_version")
        if app != APPLICATION_ID:
            raise ExperimentError("%s is not a Playtrace experiments database: check that PLAYTRACE_WORKSPACE names the workspace folder you meant" % path)
        if ver != SCHEMA_VERSION:
            raise ExperimentError("unsupported Playtrace experiments schema version %d (this build knows %d)" % (ver, SCHEMA_VERSION))
        mode = _pragma(c, "journal_mode")   # asserted, never set: WAL is set once by Rust at create
        if mode != "wal":
            raise ExperimentError("journal_mode is %s, not wal" % mode)
        for name, value in (("synchronous", "FULL"), ("fullfsync", "ON"), ("checkpoint_fullfsync", "ON"), ("foreign_keys", "ON"), ("recursive_triggers", "ON")):
            c.execute("PRAGMA %s=%s" % (name, value))
        want = {"synchronous": 2, "fullfsync": 1, "checkpoint_fullfsync": 1, "foreign_keys": 1, "recursive_triggers": 1, "busy_timeout": BUSY_TIMEOUT_MS}
        got = {k: _pragma(c, k) for k in want}
        if got != want:
            raise ExperimentError("connection settings did not take: %s" % {k: got[k] for k in want if got[k] != want[k]})
        for hook in CONNECT_HOOKS:
            hook(c)
    except BaseException:
        c.close()
        raise
    return c


@contextlib.contextmanager
def with_write(conn):
    """The one write helper: BEGIN IMMEDIATE, then COMMIT on success or ROLLBACK on any exception. Never nested."""
    if conn.in_transaction:
        raise ExperimentError("with_write called inside a transaction")
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
        conn.execute("COMMIT")
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
