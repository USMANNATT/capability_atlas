from http.server import BaseHTTPRequestHandler, HTTPServer
import json


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        if self.path in ("/fail","/recover"):
            self.server.fail = self.path == "/fail"
            self.send_response(200)
            self.end_headers()
            return
        self.send_response(503 if self.server.fail else 200)
        self.end_headers()
        self.wfile.write(json.dumps({"candidates":[{"content":{"parts":[{"text":"[]"}]}}]}).encode())


server = HTTPServer(("",9000), Handler)
server.fail = False
server.serve_forever()
