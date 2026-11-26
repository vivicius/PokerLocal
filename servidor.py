"""Poker Fichas - servidor local (só biblioteca padrão do Python).
Roda num PC, a galera abre http://IP-DO-PC:8080 no celular e tudo fica sincronizado.
"""
import copy
import json
import os
import socket
import threading
import time
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler

PORT = 8080
DIR = os.path.dirname(os.path.abspath(__file__))
SAVE = os.path.join(DIR, "estado.json")
PAGE = os.path.join(DIR, "index.html")

cond = threading.Condition()
version = 0
undo_stack = []


def fresh_state():
    return {"players": [], "pot": 0, "hand": 1, "nextId": 1, "log": []}


state = fresh_state()
if os.path.exists(SAVE):
    try:
        with open(SAVE, encoding="utf-8") as f:
            state = json.load(f)
    except Exception:
        state = fresh_state()


def lan_ips():
    ips = set()
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))  # UDP: não envia nada, só descobre a interface principal
        ips.add(s.getsockname()[0])
        s.close()
    except Exception:
        pass
    try:
        for ip in socket.gethostbyname_ex(socket.gethostname())[2]:
            if not ip.startswith("127."):
                ips.add(ip)
    except Exception:
        pass
    # rede de casa primeiro (192.168 / 10.x), depois o resto
    return sorted(ips, key=lambda ip: (not ip.startswith(("192.168.", "10.")), ip))


URLS = [f"http://{ip}:{PORT}" for ip in lan_ips()]


def find(pid):
    for p in state["players"]:
        if p["id"] == pid:
            return p
    raise ValueError("Jogador não encontrado")


def as_int(v, name="valor"):
    try:
        n = int(v)
    except (TypeError, ValueError):
        raise ValueError(f"{name} inválido")
    return n


def log(msg):
    state["log"].insert(0, {"t": time.strftime("%H:%M"), "m": msg})
    del state["log"][40:]


def apply(a):
    t = a.get("type")
    if t == "add":
        name = str(a.get("name", "")).strip()[:20]
        stack = as_int(a.get("stack"), "Fichas")
        if not name:
            raise ValueError("Coloca um nome")
        if stack < 0:
            raise ValueError("Fichas inválidas")
        if any(p["name"].lower() == name.lower() for p in state["players"]):
            raise ValueError("Já tem alguém com esse nome")
        state["players"].append({"id": state["nextId"], "name": name, "stack": stack, "bet": 0, "out": False})
        state["nextId"] += 1
        log(f"{name} sentou com {stack}")
    elif t == "remove":
        p = find(a.get("id"))
        state["players"].remove(p)
        log(f"{p['name']} saiu da mesa ({p['stack']} fichas)")
    elif t == "bet":
        p = find(a.get("id"))
        amt = as_int(a.get("amount"))
        if amt <= 0:
            raise ValueError("Valor tem que ser maior que zero")
        if amt > p["stack"]:
            raise ValueError(f"{p['name']} só tem {p['stack']}")
        p["stack"] -= amt
        p["bet"] += amt
        state["pot"] += amt
        tag = " (ALL-IN)" if p["stack"] == 0 else ""
        log(f"{p['name']} colocou {amt}{tag}")
    elif t == "fold":
        p = find(a.get("id"))
        p["out"] = not p.get("out")
        log(f"{p['name']} {'largou' if p['out'] else 'voltou pra mão'}")
    elif t == "street":
        for p in state["players"]:
            p["bet"] = 0
        log("— próxima rua —")
    elif t == "win":
        ids = a.get("ids") or []
        if not ids:
            raise ValueError("Escolhe quem ganhou")
        winners = [find(i) for i in ids]
        amt = as_int(a.get("amount", state["pot"]))
        if amt <= 0 or amt > state["pot"]:
            raise ValueError(f"Valor tem que ser entre 1 e {state['pot']}")
        share, rest = divmod(amt, len(winners))
        for i, w in enumerate(winners):
            w["stack"] += share + (1 if i < rest else 0)
        state["pot"] -= amt
        names = ", ".join(w["name"] for w in winners)
        log(f"{names} levou {amt}" + (" (dividido)" if len(winners) > 1 else ""))
        if state["pot"] == 0:
            for p in state["players"]:
                p["bet"] = 0
                p["out"] = False
            state["hand"] += 1
            log(f"══ mão #{state['hand']} ══")
    elif t == "adjust":
        p = find(a.get("id"))
        d = as_int(a.get("delta"))
        if p["stack"] + d < 0:
            raise ValueError("Ficaria negativo")
        p["stack"] += d
        log(f"{p['name']}: {'+' if d >= 0 else ''}{d} (ajuste/rebuy)")
    elif t == "reset":
        keep = bool(a.get("keepPlayers"))
        old = state["players"]
        start = as_int(a.get("stack", 0), "Fichas")
        state.clear()
        state.update(fresh_state())
        if keep:
            for p in old:
                state["players"].append({"id": state["nextId"], "name": p["name"], "stack": start, "bet": 0, "out": False})
                state["nextId"] += 1
        log("Jogo reiniciado")
    else:
        raise ValueError("Ação desconhecida")


def payload():
    s = dict(state)
    s["canUndo"] = len(undo_stack) > 0
    s["urls"] = URLS
    s["v"] = version
    return json.dumps(s, ensure_ascii=False)


def save():
    tmp = SAVE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False)
    os.replace(tmp, SAVE)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def send_body(self, code, body, ctype):
        data = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path in ("/", "/index.html"):
            with open(PAGE, "rb") as f:
                self.send_body(200, f.read(), "text/html; charset=utf-8")
        elif self.path == "/eventos":
            self.stream()
        elif self.path == "/estado":
            with cond:
                self.send_body(200, payload(), "application/json; charset=utf-8")
        else:
            self.send_body(404, "nada aqui", "text/plain; charset=utf-8")

    def stream(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "keep-alive")
        self.end_headers()
        seen = -1
        try:
            while True:
                with cond:
                    if version == seen:
                        cond.wait(timeout=15)
                    if version != seen:
                        seen = version
                        msg = f"data: {payload()}\n\n"
                    else:
                        msg = ": ping\n\n"
                self.wfile.write(msg.encode("utf-8"))
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            pass

    def do_POST(self):
        global version
        if self.path != "/acao":
            return self.send_body(404, "nada aqui", "text/plain; charset=utf-8")
        try:
            n = int(self.headers.get("Content-Length", 0))
            a = json.loads(self.rfile.read(n) or b"{}")
        except Exception:
            return self.send_body(400, json.dumps({"erro": "JSON inválido"}), "application/json")
        with cond:
            try:
                if a.get("type") == "undo":
                    if not undo_stack:
                        raise ValueError("Nada pra desfazer")
                    state.clear()
                    state.update(undo_stack.pop())
                else:
                    snap = copy.deepcopy(state)
                    apply(a)
                    undo_stack.append(snap)
                    del undo_stack[:-100]
            except ValueError as e:
                return self.send_body(400, json.dumps({"erro": str(e)}, ensure_ascii=False), "application/json; charset=utf-8")
            version += 1
            save()
            cond.notify_all()
        self.send_body(200, '{"ok":true}', "application/json")


if __name__ == "__main__":
    srv = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    srv.daemon_threads = True
    print("=" * 52)
    print("  POKER FICHAS rodando!")
    print("  Neste PC:      http://localhost:%d" % PORT)
    for u in URLS:
        print("  Nos celulares: " + u)
    print("  (todo mundo no mesmo Wi-Fi)  -  Ctrl+C pra parar")
    print("=" * 52)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
