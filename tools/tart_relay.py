"""Pass guest TLS traffic through the Studio to its selected inference endpoint."""
import argparse
import ipaddress
import selectors
import socket
import socketserver
import subprocess

from workbench_vm import MACHINE, guest


class Relay(socketserver.BaseRequestHandler):
    def handle(self):
        if self.client_address[0] != self.server.guest_ip:
            return
        with socket.create_connection((self.server.target, 443), timeout=10) as upstream:
            upstream.settimeout(None)
            with selectors.DefaultSelector() as selector:
                selector.register(self.request, selectors.EVENT_READ, upstream)
                selector.register(upstream, selectors.EVENT_READ, self.request)
                while events := selector.select(timeout=600):
                    for key, _ in events:
                        data = key.fileobj.recv(65536)
                        if not data:
                            return
                        key.data.sendall(data)


class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('target')
    args = parser.parse_args()
    route = guest(['/sbin/route','-n','get','default'], capture_output=True,text=True).stdout
    gateway = next(line.split()[1] for line in route.splitlines() if line.strip().startswith('gateway:'))
    if not ipaddress.ip_address(gateway).is_private:
        raise ValueError('Expected a private VM gateway')
    peer = subprocess.check_output(['tart','ip',MACHINE], text=True).strip()
    with Server((gateway,18443),Relay) as server:
        server.guest_ip = str(ipaddress.IPv4Address(peer))
        server.target = args.target
        server.serve_forever()


if __name__ == '__main__':
    main()
