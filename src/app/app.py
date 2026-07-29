
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel
from typing import Optional, Dict, Any
from pathlib import Path
import asyncio
from fastapi.responses import StreamingResponse
from .main import TRACE_QUEUE

from .main import run_agent

app = FastAPI()


BASE_DIR = Path(__file__).parent

templates = Jinja2Templates(
    directory=str(BASE_DIR / "templates")
)

# ==================================================
# Request Model
# ==================================================

class ChatRequest(BaseModel):
    query: str
    user_context: Optional[Dict[str, Any]] = None


# ==================================================
# Health
# ==================================================

@app.get("/health")
async def health():
    return {"status": "ok"}


# ==================================================
# Home Page
# ==================================================

@app.get("/", response_class=HTMLResponse)
@app.get("/", response_class=HTMLResponse)
async def home(request: Request):

    return templates.TemplateResponse(
        request=request,
        name="index.html",
        context={}
    )


# ==================================================
# Chat Endpoint
# ==================================================
while not TRACE_QUEUE.empty():
    TRACE_QUEUE.get()
    
@app.post("/chat")
async def chat(req: ChatRequest):
    while not TRACE_QUEUE.empty():
        TRACE_QUEUE.get()
    result = await asyncio.to_thread(
        run_agent,
        req.query,
        req.user_context
    )
    return result

@app.get("/stream")
async def stream_trace():

    print(
    "✅ SSE CLIENT CONNECTED",
        flush=True
    )

    async def event_generator():

        while True:

            while not TRACE_QUEUE.empty():

                message = TRACE_QUEUE.get()

                print(
                    f"SENDING TRACE -> {message}",
                    flush=True
                )

                yield f"data: {message}\n\n"

            await asyncio.sleep(0.1)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream"
    )

@app.get("/trace-ui")
async def trace_ui():

    return HTMLResponse(
        """
<!DOCTYPE html>
<html>
<head>

<title>Agent Audit Console</title>

<style>

body{
    margin:0;
    background:#111;
    color:#00ff66;
    font-family:Consolas;
}

#trace{

    height:100vh;

    overflow-y:auto;

    padding:20px;

    white-space:pre-wrap;
}

</style>

</head>

<body>

<div id="trace">
Waiting for trace...
</div>

<script>

const traceDiv =
    document.getElementById(
        "trace"
    );

const eventSource =
    new EventSource(
        "/stream"
    );

eventSource.onopen =
function(){

    console.log(
        "✅ Connected to SSE stream"
    );
};

eventSource.onmessage =
function(event){

    if(
        traceDiv.innerText ===
        "Waiting for trace..."
    ){
        traceDiv.innerText = "";
    }

    traceDiv.innerText +=
        event.data + "\\n";

    traceDiv.scrollTop =
        traceDiv.scrollHeight;
};

eventSource.onerror =
function(error){

    console.error(
        "❌ SSE Connection Error",
        error
    );
};

</script>
</body>
</html>
"""
    )