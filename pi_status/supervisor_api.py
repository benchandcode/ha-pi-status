"""Token-free access to the Supervisor API over its per-app Unix socket."""
import contextlib
import errno
import http.client
import json
import os
import signal
import socket
import threading
import urllib.error

DEFAULT_SOCKET = "/run/supervisor/api/supervisor.sock"
_broker = None
_broker_pid = None
_lock = threading.Lock()


def socket_path():
    return os.environ.get("SUPERVISOR_SOCKET") or DEFAULT_SOCKET


def _direct(path, timeout):
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        sock.settimeout(timeout)
        sock.connect(path)
        return sock
    except BaseException:
        sock.close()
        raise


def _serve(channel, path):
    # This small root helper only opens connections to the Supervisor socket.
    # The main process drops privileges and cannot open the root-only socket.
    try:
        signal.signal(signal.SIGTERM, signal.SIG_DFL)
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        keep = channel.fileno()
        for name in os.listdir("/proc/self/fd"):
            fd = int(name)
            if fd > 2 and fd != keep:
                try:
                    os.close(fd)
                except OSError:
                    pass
        while True:
            msg = channel.recv(1)
            if not msg:
                break
            try:
                conn = _direct(path, 5)
            except OSError as exc:
                channel.send(str(exc.errno or errno.EIO).encode("ascii"))
                continue
            try:
                socket.send_fds(channel, [b"0"], [conn.fileno()])
            finally:
                conn.close()
    finally:
        os._exit(0)


def start():
    """Start the connection helper before the main process drops root."""
    global _broker, _broker_pid
    if _broker is not None:
        return
    path = socket_path()
    parent, child = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
    try:
        pid = os.fork()
    except BaseException:
        parent.close()
        child.close()
        raise
    if pid == 0:
        parent.close()
        _serve(child, path)
    child.close()
    parent.settimeout(15)
    _broker = parent
    _broker_pid = pid


def stop():
    global _broker, _broker_pid
    with _lock:
        if _broker is not None:
            _broker.close()
            _broker = None
        if _broker_pid is not None:
            try:
                os.waitpid(_broker_pid, os.WNOHANG)
            except ChildProcessError:
                pass
            _broker_pid = None


def _connect(timeout):
    if _broker is None:
        return _direct(socket_path(), timeout)
    with _lock:
        if _broker is None:
            raise OSError(errno.ENOTCONN, "Supervisor connection helper stopped")
        try:
            _broker.send(b"1")
            msg, fds, _flags, _addr = socket.recv_fds(_broker, 32, 1)
        except OSError:
            # The helper's replies could otherwise get out of sync.
            _broker.close()
            raise
        if not msg:
            for fd in fds:
                os.close(fd)
            raise ConnectionError("Supervisor connection helper exited")
        if msg != b"0" or not fds:
            for fd in fds:
                os.close(fd)
            code = int(msg) if msg.isdigit() and msg != b"0" else errno.EIO
            raise OSError(code, os.strerror(code))
        try:
            sock = socket.socket(fileno=fds[0])
        except BaseException:
            os.close(fds[0])
            raise
        sock.settimeout(timeout)
        return sock


class _UnixHTTPConnection(http.client.HTTPConnection):
    def __init__(self, timeout):
        super().__init__("localhost", timeout=timeout)

    def connect(self):
        self.sock = _connect(self.timeout)


@contextlib.contextmanager
def open_request(path, timeout=4, body=None, headers=None):
    h = dict(headers or {})
    data = None
    method = "GET"
    if body is not None:
        h.setdefault("Content-Type", "application/json")
        data = json.dumps(body).encode()
        method = "POST"
    conn = _UnixHTTPConnection(timeout)
    resp = None
    try:
        try:
            conn.request(method, path, body=data, headers=h)
            resp = conn.getresponse()
        except http.client.HTTPException as exc:
            raise ConnectionError("Invalid Supervisor API response") from exc
        if not 200 <= resp.status < 300:
            raise urllib.error.HTTPError(
                "http://localhost" + path, resp.status, resp.reason, resp.headers, resp
            )
        yield resp
    except http.client.HTTPException as exc:
        raise ConnectionError("Invalid Supervisor API response") from exc
    finally:
        if resp is not None:
            resp.close()
        conn.close()
