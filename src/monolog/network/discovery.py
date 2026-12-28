from zeroconf import Zeroconf, ServiceInfo, ServiceBrowser, ServiceListener
import re
import socket
from monolog import PROTOCOL_VERSION, __version__
from monolog.crypto_core import hashing
from monolog.updates import version_tuple
import time

SYNC_SERVICE = "_monolog-sync._tcp.local."
PAIR_SERVICE = "_monolog-pair._tcp.local."

# What a beacon says besides the identity hash. Every later release must keep
# these two names and the service types above, or older ones can't warn about it.
PROTOCOL_FIELD = b"PROTOCOL"
VERSION_FIELD = b"APP-VERSION"


def sync_problem(data: dict) -> str:
    """'' if this device can sync with the one in data (an entry of
    discovered_vaults), else a sentence saying which device to update.

    A hint, not a security check: beacons are not signed. It keeps two
    incompatible releases from trying, it does not make a connection safe.
    """
    theirs = (data or {}).get("protocol", 1)
    if theirs == PROTOCOL_VERSION:
        return ""
    version = (data or {}).get("version") or ""
    if theirs > PROTOCOL_VERSION:
        return (f"It runs a newer MonoLog{' ' + version if version else ''}, which can't sync with this one "
                f"({__version__}). Update MonoLog on this device.")
    return (f"It runs an older MonoLog{' ' + version if version else ''}, which can't sync with this one "
            f"({__version__}). Update MonoLog on that device.")


def _is_older(version: str) -> bool:
    """Is version lower than this app's? A device that sends none counts as 0.1.0."""
    # As numbers: 0.1.9 is lower than 0.1.10, which it would not be as text.
    return version_tuple(version or "0.1.0") < version_tuple(__version__)


def older_version(data: dict) -> str:
    """The version to show for a device that runs an older MonoLog but can still
    sync with this one; '' if it is not older, or if sync_problem() applies."""
    version = (data or {}).get("version") or ""
    if not data or sync_problem(data) or not _is_older(version):
        return ""
    return version or "0.1.5 or older"          # those releases do not say which one they are


def version_notice(data: dict) -> str:
    """older_version() as a sentence, or ''. Only advice: sync still works."""
    version = older_version(data)
    return (f"It runs an older MonoLog ({version}). Sync still works, but it misses the fixes made since. "
            "Update MonoLog on that device.") if version else ""


def _checked(protocol: str, version: str) -> dict:
    """Anyone on the network can send these, so only plain numbers are accepted.
    No protocol means 1, no version means ''."""
    return {"protocol": int(protocol) if re.fullmatch(r"[1-9][0-9]{0,3}", protocol) else 1,
            "version": version if re.fullmatch(r"[0-9]{1,4}(\.[0-9]{1,4}){1,3}", version) else ""}


def _read_version(properties: dict) -> dict:
    """{"protocol", "version"} from a beacon's TXT record. 0.1.5 and older send neither."""
    def text(field):
        return (properties.get(field) or b"").decode("ascii", "replace")
    return _checked(text(PROTOCOL_FIELD), text(VERSION_FIELD))


def read_device_info(meta: dict) -> dict:
    """{"protocol", "version"} from the DEVC_ID message of a pairing, for sync_problem().
    0.1.6 and older send no protocol, and "1.0" as their version whatever they are."""
    version = str(meta.get("app_version", ""))
    return _checked(str(meta.get("protocol", "")), "" if version == "1.0" else version)


class DesktopDiscover(ServiceListener):
    def __init__(self):
        self.zc = Zeroconf()
        self.discovered_vaults = {}
        self.sync_info = None
        self.pair_info = None
        
        # We now keep one permanent browser alive instead of recreating it
        self.browser = None
        
        self.my_port = None
        self.mdns_safe_hash_str = None
        self.device_name = socket.gethostname()

        # Called as fn(name, data) when a device's SYNC beacon appears or
        # changes (the auto-sync daemon uses it to sync with it at once).
        self.on_sync_peer = None
    
    @staticmethod
    def get_local_ipv4():
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(('8.8.8.8', 1))  
            ip = s.getsockname()[0]
        except:
            ip = '127.0.0.1' 
        finally:
            s.close()
        return ip

    def broadcast_presence(self, dsa_pub_key: bytes, port: int = 65432):
        self.set_identity(dsa_pub_key, port)
        self.start_sync_beacon()
    
    def set_identity(self, dsa_pub_key: bytes, port: int = 65432):
        self.my_port = port
        raw_hash = hashing.hash_key(dsa_pub_key)
        self.mdns_safe_hash_str = hashing.hash_convert_str(raw_hash)

    def _create_service_info(self, service_type: str) -> ServiceInfo:
        broadcaster_device = f"{self.device_name}-{self.my_port}"
        local_ip = self.get_local_ipv4()
        
        return ServiceInfo(
            type_ = service_type,
            name = f"{broadcaster_device}.{service_type}",
            addresses = [socket.inet_aton(local_ip)],
            port = self.my_port,
            properties = {
                b"ML-DSA-HASH" : self.mdns_safe_hash_str.encode('utf-8'),
                PROTOCOL_FIELD : str(PROTOCOL_VERSION).encode('ascii'),
                VERSION_FIELD : __version__.encode('ascii'),
            },
            server = f"{broadcaster_device}.local."
        )

    # ==================== BEACON CONTROLS ====================
    def start_sync_beacon(self):
        if not self.sync_info and self.my_port:
            self.sync_info = self._create_service_info(SYNC_SERVICE)
            self.zc.register_service(self.sync_info)
            
            # Start the permanent background scanner as soon as the beacon goes live
            if not self.browser:
                self.browser = ServiceBrowser(self.zc, [SYNC_SERVICE, PAIR_SERVICE], self)

    def stop_sync_beacon(self):
        if self.sync_info:
            self.zc.unregister_service(self.sync_info)
            self.sync_info = None

    def start_pairing_beacon(self):
        if not self.pair_info and self.my_port:
            self.pair_info = self._create_service_info(PAIR_SERVICE)
            self.zc.register_service(self.pair_info)

        if not self.browser:
            self.browser = ServiceBrowser(
                self.zc,
                [SYNC_SERVICE, PAIR_SERVICE],
                self
            )

    def stop_pairing_beacon(self):
        # Withdraw the pairing announcement, exactly as stop_sync_beacon does
        # for the sync one. When pairing was never on there is nothing to do:
        # this must never register the pairing service (L11).
        if self.pair_info:
            info, self.pair_info = self.pair_info, None
            self.zc.unregister_service(info)

    # ==================== SCANNING & ROUTING ====================
    def scan_for_devices(self, scan_time_seconds=5, mode="SYNC"):
        if not self.browser:
            self.browser = ServiceBrowser(
                self.zc,
                [SYNC_SERVICE, PAIR_SERVICE],
                self
            )
        if scan_time_seconds > 0:
            time.sleep(scan_time_seconds)
            
        filtered_vaults = {}
        for name, data in self.discovered_vaults.items():
            if mode == "SYNC" and data.get("mode") != "SYNC":
                continue
            if mode == "PAIR" and data.get("mode") != "PAIR":
                continue
            filtered_vaults[name] = data
            
        return filtered_vaults
    
    def _first(self, check, peer_hash: bytes) -> str:
        """What check() says about a device by its identity hash; '' if it is not online."""
        wanted = hashing.hash_convert_str(peer_hash)
        found = (check(d) for d in list(self.discovered_vaults.values()) if d.get("ML-DSA-HASH") == wanted)
        return next((text for text in found if text), "")

    def problem_with(self, peer_hash: bytes) -> str:
        return self._first(sync_problem, peer_hash)

    def older_version_of(self, peer_hash: bytes) -> str:
        return self._first(older_version, peer_hash)

    def notice_about(self, peer_hash: bytes) -> str:
        return self._first(version_notice, peer_hash)

    def add_service(self, zc, type_, name):


        info = zc.get_service_info(type_, name)

        if not info:
            return

        discovered_ip = socket.inet_ntoa(info.addresses[0])

        if discovered_ip == self.get_local_ipv4() and info.port == self.my_port:
            return

        hash_bytes = info.properties.get(b"ML-DSA-HASH", b"")
        extracted_hash_str = hash_bytes.decode("utf-8") if hash_bytes else ""

        beacon_mode = "PAIR" if "pair" in type_.lower() else "SYNC"

        self.discovered_vaults[name] = {
            "ip": discovered_ip,
            "port": info.port,
            "ML-DSA-HASH": extracted_hash_str,
            "mode": beacon_mode,
            **_read_version(info.properties)
        }

        listener = getattr(self, "on_sync_peer", None)
        if listener and beacon_mode == "SYNC":
            try:
                listener(name, dict(self.discovered_vaults[name]))
            except Exception:
                pass
    
    def update_service(self, zc, type_, name):
        # Zeroconf calls this if a property changes; we just re-add it to update the dict
        self.add_service(zc, type_, name)
    
    def remove_service(self, zc, type_, name):
        if name in self.discovered_vaults:
            del self.discovered_vaults[name]
    
    def cleanup(self):
        if self.browser:
            try:
                self.browser.cancel()
            except Exception:
                pass
            self.browser = None
            
        self.stop_sync_beacon()
        self.stop_pairing_beacon()
        
        try:
            self.zc.close()
        except Exception:
            pass