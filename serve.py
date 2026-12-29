from pathlib import Path
import socket
import sys
import uvicorn

folder = Path(sys.argv[1])
sys.path.insert(0, str(folder))
with socket.socket() as listener:
    if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    else:
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        listener.bind(("127.0.0.1", int(sys.argv[2])))
    except OSError:
        sys.exit(42)
    listener.listen(64)
    (folder / "bound").touch()
    uvicorn.Server(uvicorn.Config(sys.argv[3] if len(sys.argv)>3 else "demo:app", log_level="error", access_log=False)).run(sockets=[listener])
