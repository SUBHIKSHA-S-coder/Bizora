"""BIZORA AI Business Assistant - chat screen, question API and the assistant's query log."""
import json
from flask import Blueprint, render_template, request, jsonify, g, abort, current_app
from services import security, assistant as A, permissions as P, llm
from services.db import read_only, business_write, open_assistant

bp = Blueprint("assistant", __name__)


@bp.route("/assistant/")
@security.permission_required("assistant.view")
def index():
    con = read_only()
    convs = A.conversations(con, g.user["user_id"])
    conv, msgs = None, []
    cid = request.args.get("c", type=int)
    if cid:
        conv, msgs = A.conversation(con, g.user["user_id"], cid)
        if not conv:
            abort(404)                     # another user's conversation is simply "not found"
    elif not request.args.get("new") and convs:
        conv, msgs = A.conversation(con, g.user["user_id"], convs[0]["id"])
    return render_template("assistant/index.html", convs=convs, conv=conv, msgs=msgs, examples=A.examples_for(g.user["role"]),
                           role_name=A.ROLE_NAMES.get(g.user["role"], g.user["role"]))


@bp.route("/api/assistant/ask", methods=["POST"])
@security.permission_required("assistant.view")
def ask():
    data = request.get_json(silent=True) or {}
    question = str(data.get("question") or "").strip()
    if not question:
        return jsonify(error="Type a question first."), 400
    if len(question) > 500:
        return jsonify(error="Please keep questions under 500 characters."), 400
    context = A.last_context(read_only(), g.user["user_id"], data.get("conversation_id"))
    con = open_assistant(current_app.config["DATABASE"])
    try:
        outcome, resp = A.answer(con, g.user, question, context=context)
    finally:
        con.close()
    if outcome == "answered" and resp.get("kind") == "data":
        summary = llm.summarise(question, resp)            # None unless BIZORA_LLM=anthropic is switched on
        if summary:
            resp["ai_summary"] = summary
    conv_id, msg_id = A.save(business_write(), g.user, data.get("conversation_id"), question, outcome, resp)
    return jsonify(conversation_id=conv_id, message_id=msg_id, question=question, outcome=outcome, response=resp)


@bp.route("/assistant/log")
@security.permission_required(P.ADMIN_SECURITY_LOG)
def log():
    outcome = request.args.get("outcome", "")
    sql = "SELECT id, created_at, username, role, question, intent, confidence, outcome, rows_returned, elapsed_ms FROM assistant_messages"
    args = []
    if outcome in ("answered", "denied", "blocked", "unknown", "error"):
        sql += " WHERE outcome=?"; args.append(outcome)
    rows = read_only().execute(sql + " ORDER BY id DESC LIMIT 300", args).fetchall()
    counts = dict(read_only().execute("SELECT outcome, COUNT(*) FROM assistant_messages GROUP BY outcome").fetchall())
    return render_template("assistant/log.html", rows=rows, outcome=outcome, counts=counts)
