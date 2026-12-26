"""Passive recovery signals, consulted only during a failed live sync."""
import ctypes as c
import winreg

def local_signature():
    # Keep only process-local hashes, never log addresses, PAC URLs or proxy data.
    proxy = None
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Internet Settings") as key:
            values = []
            for name in ("ProxyEnable", "ProxyServer", "AutoConfigURL"):
                try:
                    values.append(str(winreg.QueryValueEx(key, name)[0]))
                except OSError:
                    values.append(None)
            proxy = hash(tuple(values))
    except OSError:
        pass

    interfaces = None
    try:
        # MIB_IPADDRTABLE rows start with the local IPv4 address and interface index.
        get_table = c.windll.iphlpapi.GetIpAddrTable
        size = c.c_ulong()
        if get_table(None, c.byref(size), 0) == 122 and 4 <= size.value <= 1048576:
            buf = c.create_string_buffer(size.value)
            if get_table(buf, c.byref(size), 0) == 0:
                count = int.from_bytes(buf[:4], "little")
                if 4 + 24*count <= size.value:
                    interfaces = hash(tuple(sorted(buf[i:i+8] for i in range(4,4+24*count,24))))
    except (OSError, AttributeError):
        pass
    return proxy, interfaces


class Recovery:
    def __init__(self):
        self.failed = set()
        self.pending = {}
        self.last = {}
        self.previous = None
        self.check_at = 0.0

    def result(self, source, ok, now, transient=True):
        recovered = ok and source in self.failed
        if not ok and transient:
            self.failed.add(source)
        else:
            self.failed.discard(source)
            self.pending.pop(source, None)
        if recovered:
            for other in self.failed:
                self.pending[other] = now
        if not self.failed:
            self.previous = None
            self.check_at = 0
        return recovered

    def due(self, now, running, started):
        if not self.failed:
            return []
        if now >= self.check_at:
            self.check_at = now + 3
            current = local_signature()
            if self.previous is not None and any(
                    a is not None and b is not None and a != b
                    for a,b in zip(self.previous,current)):
                for source in self.failed:
                    self.pending.setdefault(source,now)
            self.previous = current
        ready = []
        for source, signal in list(self.pending.items()):
            if started[source] >= signal or now-signal > 60:
                del self.pending[source]
            elif not running[source] and now-signal >= 2 and now-self.last.get(source,-1e9) >= 30:
                del self.pending[source]
                self.last[source] = now
                ready.append(source)
        return ready
