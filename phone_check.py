"""Check the Relay instance before starting private access to its port."""
import http.client
import sys

try:
    c = http.client.HTTPConnection("127.0.0.1", 8765, timeout=4)
    c.request("GET", "/")
    res = c.getresponse()
    ok = res.status == 200 and b"<title>Relay " in res.read(8192)
    c.close()
except OSError:
    ok = False
if not ok:
    sys.exit("Start the Relay app on this PC before using Phone.cmd.")
