"""Read-only network policy for the shared portal."""
import ipaddress

PORT = 18793
PRIVATE = tuple(map(ipaddress.ip_network, ("10.0.0.0/8","172.16.0.0/12","192.168.0.0/16")))


def allowed_subnet(address):
    ip = ipaddress.IPv4Address(address)
    if not any(ip in net for net in PRIVATE):
        raise ValueError("A private LAN address is required")
    subnet = ipaddress.ip_network(f"{ip}/24", strict=False)

    return subnet


def public_data(data):
    return {k:v for k,v in data.items() if k in {
        "source","services","rows","points","marks","status","reports","active",
        "start","end","physical_positions","analysis","placement","placement_time"}} | {"local":False}
