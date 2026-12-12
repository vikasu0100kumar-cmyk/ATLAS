"use strict";

// ============================================================
// APPLICATION CONFIGURATION
// ============================================================

const $ = id => document.getElementById(id);

const node = (tag, cls, text) => {
    const el = document.createElement(tag);

    if (cls) el.className = cls;
    if (text !== undefined) el.textContent = String(text);

    return el;
};

const uuid = () => crypto.randomUUID();

const storageKey = "atlas_conversation_id";

let conversationId =
    sessionStorage.getItem(storageKey) || uuid();

sessionStorage.setItem(storageKey, conversationId);

let chatBusy = false;
let uploading = false;
let toastTimer;
let docsCache = [];

let historyVersion = 0;
let docsVersion = 0;
let approvalVersion = 0;
let metricsVersion = 0;

const statusClasses = new Set([
    "ready",
    "pending",
    "processing",
    "failed",
    "approved",
    "rejected"
]);


// ============================================================
// STATUS BADGES
// ============================================================

function badge(status) {

    const value = String(status || "unknown").toLowerCase();

    return node(
        "span",
        "badge " + (statusClasses.has(value) ? value : ""),
        value
    );
}


// ============================================================
// TOAST NOTIFICATIONS
// ============================================================

function toast(message, error = false) {

    const el = $("toast");

    clearTimeout(toastTimer);

    el.textContent = message;

    el.className = "toast" + (error ? " error" : "");

    toastTimer = setTimeout(() => {
        el.classList.add("hidden");
    }, 4500);
}


// ============================================================
// API CLIENT
// ============================================================

async function api(path, options = {}) {

    const response = await fetch(path, {
        ...options,

        headers: {
            ...(options.body
                ? { "Content-Type": "application/json" }
                : {}),

            ...(options.headers || {})
        }
    });

    let data;

    try {

        data = await response.json();

    } catch {

        throw new Error(
            `Unexpected server response (${response.status})`
        );
    }

    if (!response.ok) {

        const detail = data?.detail;

        throw new Error(
            typeof detail === "string"
                ? detail
                : Array.isArray(detail)
                    ? detail.map(
                        x => x.msg || "Invalid input"
                    ).join("; ")
                    : `Request failed (${response.status})`
        );
    }

    return data;
}


const post = (path, data) => api(path, {

    method: "POST",
    body: JSON.stringify(data)

});


// ============================================================
// DATE FORMATTING
// ============================================================

function dateLabel(value) {

    if (!value) return "—";
        const d = new Date(value);
    return Number.isNaN(d.getTime())
        ? "—"
        : d.toLocaleString();
}


// ============================================================
// MOBILE SIDEBAR
// ============================================================

function closeMenu() {

    $("sidebar").classList.remove("open");

    $("menuToggle").setAttribute(
        "aria-expanded",
        "false"
    );
}


$("menuToggle").onclick = () => {

    const open = $("sidebar").classList.toggle("open");

    $("menuToggle").setAttribute(
        "aria-expanded",
        String(open)
    );
};


// ============================================================
// PAGE NAVIGATION
// ============================================================

function view(name) {

    const labels = {

        chat: [
            "Knowledge chat",
            "KNOWLEDGE"
        ],

        docs: [
            "Document management",
            "DOCUMENTS"
        ],

        approval: [
            "Approval requests",
            "APPROVALS"
        ],

        admin: [
            "Operational overview",
            "METRICS"
        ]
    };

    for (const key of Object.keys(labels)) {

        const active = key === name;

        $(key + "View").classList.toggle(
            "hidden",
            !active
        );

        $(key + "Tab").classList.toggle(
            "active",
            active
        );

        if (active) {

            $(key + "Tab").setAttribute(
                "aria-current",
                "page"
            );

        } else {

            $(key + "Tab").removeAttribute(
                "aria-current"
            );
        }
    }

    $("heading").textContent = labels[name][0];

    $("breadcrumb").textContent = labels[name][1];

    closeMenu();

    if (name === "docs") loadDocs();

    if (name === "approval") loadApprovals();

    if (name === "admin") loadMetrics();

    if (name === "chat") scrollChat(false);
}


for (const name of [
    "chat",
    "docs",
    "approval",
    "admin"
]) {

    $(name + "Tab").onclick = () => view(name);
}


// ============================================================
// CHAT SCROLLING
// ============================================================

function scrollChat(smooth = true) {

    const scroll = $("chatScroll");

    scroll.scrollTo({

        top: scroll.scrollHeight,

        behavior:

            smooth &&
            !matchMedia(
                "(prefers-reduced-motion: reduce)"
            ).matches

                ? "smooth"
                : "auto"
    });
}


// ============================================================
// WELCOME SCREEN
// ============================================================

function syncWelcome() {

    $("welcome").classList.toggle(

        "hidden",

        $("messages").children.length > 0

    );
}


// ============================================================
// CHARACTER COUNTER
// ============================================================

function updateCount() {

    $("charCount").textContent =
        `${$("question").value.length} / 2000`;
}


// ============================================================
// CHAT LOADING STATE
// ============================================================

function setChatBusy(busy) {

    chatBusy = busy;

    $("sendButton").disabled = busy;

    $("newChat").disabled = busy;

    $("chatForm").setAttribute(
        "aria-busy",
        String(busy)
    );
}


// ============================================================
// BUTTON HELPER
// ============================================================

function action(label, handler, cls = "") {

    const button = node(
        "button",
        cls,
        label
    );

    button.type = "button";

    button.onclick = handler;

    return button;
}


// ============================================================
// RENDER CHAT MESSAGE
// ============================================================

function addMessage(
    content,
    kind,
    sources = [],
    options = {}
) {

    const el = node(

        "article",

        `message ${kind}${options.loading ? " loading" : ""}`

    );

    // Message avatar

    el.append(

        node(
            "div",
            "message-avatar",
            kind === "user" ? "U" : "✦"
        )

    );

    // Message content

    const body = node(
        "div",
        "message-body"
    );

    body.append(

        node(
            "div",
            "message-name",
            kind === "user" ? "You" : "Atlas"
        ),

        node(
            "div",
            "message-text",
            content
        )

    );

    el.append(body);


    // Supporting evidence

    if (Array.isArray(sources) && sources.length) {

        const wrap = node(
            "div",
            "sources"
        );

        wrap.append(

            node(
                "div",
                "sources-label",
                "SUPPORTING EVIDENCE"
            )

        );

        for (const source of sources) {

            const details = node("details");

            details.append(

                node(

                    "summary",
                    "",

                    `[${source.index ?? "?"}] ` +
                    `${source.title || "Document"} — ` +
                    `page ${source.page ?? 1}`

                ),

                node(
                    "p",
                    "",
                    source.excerpt || ""
                )

            );

            wrap.append(details);
        }

        body.append(wrap);
    }


    // Assistant message actions

    if (
        kind === "assistant" &&
        !options.loading &&
        !options.historical
    ) {

        const actions = node(
            "div",
            "message-actions"
        );


        // Copy answer

        actions.append(

            action("Copy answer", async () => {

                try {

                    await navigator.clipboard.writeText(
                        content
                    );

                    toast("Answer copied");

                } catch {

                    toast(
                        "Clipboard unavailable",
                        true
                    );
                }
            })

        );


        // User feedback

        if (sources?.length) {

            const buttons = [];

            for (const [label, rating] of [

                ["Helpful", 1],
                ["Not helpful", -1]

            ]) {

                const button = action(

                    label,

                    async () => {

                        buttons.forEach(
                            b => b.disabled = true
                        );

                        try {

                            await post(
                                "/api/feedback",
                                {
                                    rating,

                                    document_id:
                                        sources[0].document_id
                                        || null
                                }
                            );

                            toast("Feedback saved");

                        } catch (e) {

                            buttons.forEach(
                                b => b.disabled = false
                            );

                            toast(e.message, true);
                        }
                    }
                );

                buttons.push(button);

                actions.append(button);
            }
        }


        // Human approval request

        if (options.status === "pending_approval") {

            actions.append(

                action(
                    "Review approval request →",
                    () => view("approval")
                )

            );
        }

        body.append(actions);
    }

    $("messages").append(el);

    syncWelcome();

    scrollChat(!options.historical);

    return el;
}


// ============================================================
// RESTORE CONVERSATION HISTORY
// ============================================================

async function restoreHistory() {

    const version = ++historyVersion;

    const id = conversationId;

    setChatBusy(true);

    try {

        const r = await api(

            `/api/conversations/${encodeURIComponent(id)}/messages`

        );

        if (
            version !== historyVersion ||
            id !== conversationId
        ) {

            return;
        }

        for (const m of r.messages || []) {

            if (
                m.role === "user" ||
                m.role === "assistant"
            ) {

                addMessage(
                    m.content,
                    m.role,
                    [],
                    {
                        historical: true
                    }
                );
            }
        }

    } catch (e) {

        if (version === historyVersion) {

            toast(
                "Could not restore conversation: " +
                e.message,
                true
            );
        }

    } finally {

        if (version === historyVersion) {

            setChatBusy(false);

            syncWelcome();

            scrollChat(false);
        }
    }
}


// ============================================================
// NEW CONVERSATION
// ============================================================

$("newChat").onclick = () => {

    if (chatBusy) return;

    historyVersion++;

    conversationId = uuid();

    sessionStorage.setItem(
        storageKey,
        conversationId
    );

    $("messages").replaceChildren();

    $("question").value = "";

    updateCount();

    syncWelcome();

    view("chat");

    $("question").focus();

    toast("Started a new conversation");
};


// ============================================================
// CHAT INPUT EVENTS
// ============================================================

$("question").addEventListener(
    "input",
    updateCount
);


// Enter to send
// Shift + Enter to insert a new line

$("question").addEventListener(
    "keydown",

    e => {

        if (
            e.key === "Enter" &&
            !e.shiftKey &&
            !e.isComposing
        ) {

            e.preventDefault();

            if (!chatBusy) {

                $("chatForm").requestSubmit();
            }
        }
    }
);


// Suggested questions

document.querySelectorAll("[data-q]").forEach(

    b => {

        b.onclick = () => {

            $("question").value = b.dataset.q;

            updateCount();

            $("question").focus();
        };
    }
);


// ============================================================
// SEND CHAT REQUEST
// ============================================================

$("chatForm").onsubmit = async e => {

    e.preventDefault();

    if (chatBusy) return;

    const q = $("question").value.trim();

    if (q.length < 3) {

        toast(
            "Enter at least three characters",
            true
        );

        return;
    }

    const id = conversationId;

    setChatBusy(true);

    // Display user question

    addMessage(q, "user");

    $("question").value = "";

    updateCount();


    // Display loading message

    const loading = addMessage(

        "Searching approved documents…",

        "assistant",

        [],

        {
            loading: true
        }

    );

    try {

        const r = await post(

            "/api/chat",

            {

                question: q,

                conversation_id: id

            }
        );

        loading.remove();

        if (id !== conversationId) return;

        if (r.conversation_id) {

            conversationId = r.conversation_id;

            sessionStorage.setItem(
                storageKey,
                conversationId
            );
        }


        // Render generated answer and citations

        addMessage(

            r.answer || "No answer returned",

            "assistant",

            r.sources || [],

            {
                status: r.status
            }

        );

    } catch (err) {

        loading.remove();

        addMessage(
            err.message,
            "error"
        );

    } finally {

        setChatBusy(false);

        $("question").focus();
    }
};


// ============================================================
// DOCUMENT LIBRARY RENDERING
// ============================================================

function renderDocs() {

    const root = $("docs");

    const filter = $("docFilter")
        .value.trim().toLowerCase();

    root.replaceChildren();

    const docs = docsCache.filter(

        d => `${d.title} ${d.status}`
            .toLowerCase()
            .includes(filter)

    );

    if (!docs.length) {

        root.append(

            node(
                "div",
                "empty-state",

                filter

                    ? "No matching documents."

                    : "No documents yet. Upload one to get started."
            )

        );

        return;
    }

    for (const d of docs) {

        const card = node(
            "article",
            "document-card"
        );

        const suffix = String(d.title || "")
            .split(".")
            .pop()
            .toUpperCase();


        // File type icon

        card.append(

            node(
                "span",
                "doc-icon",

                suffix.length <= 4
                    ? suffix
                    : "FILE"
            )

        );


        // Document information

        const info = node(
            "div",
            "doc-info"
        );

        info.append(

            node(
                "strong",
                "",
                d.title || "Untitled"
            ),

            node(
                "small",
                "",
                `Version ${d.current_version ?? 1} · ` +
                `${dateLabel(d.created_at)}`
            )

        );

        card.append(
            info,
            badge(d.status)
        );

        root.append(card);
    }
}


// ============================================================
// LOAD DOCUMENTS
// ============================================================

async function loadDocs() {

    const version = ++docsVersion;

    $("docs").textContent = "Loading documents…";

    try {

        const r = await api("/api/documents");

        if (version !== docsVersion) return;

        docsCache = Array.isArray(r.documents)
            ? r.documents
            : [];

        renderDocs();

    } catch (e) {

        if (version === docsVersion) {

            $("docs").replaceChildren(

                node(
                    "div",
                    "error-text",
                    e.message
                )

            );
        }
    }
}


$("docFilter").oninput = renderDocs;

$("refreshDocs").onclick = loadDocs;


// ============================================================
// DOCUMENT FILE SELECTION
// ============================================================

$("file").onchange = () => {

    $("fileName").textContent =

        $("file").files[0]?.name

        || "No file selected";
};


// ============================================================
// UPLOAD PROGRESS
// ============================================================

function uploadStage(text) {

    $("uploadProgress").classList.remove(
        "hidden"
    );

    $("uploadProgress").textContent = text;
}


// ============================================================
// DOCUMENT UPLOAD TO AWS S3
// ============================================================

$("uploadForm").onsubmit = async e => {

    e.preventDefault();

    if (uploading) return;

    const f = $("file").files[0];

    if (!f) return;


    // Validate file size: 10 MiB

    if (f.size > 10485760) {

        toast(
            "Maximum file size is 10 MiB",
            true
        );

        return;
    }


    // Validate file type

    if (!/\.(pdf|docx|txt|md)$/i.test(f.name)) {

        toast(
            "Choose PDF, DOCX, TXT or Markdown",
            true
        );

        return;
    }

    uploading = true;

    $("uploadButton").disabled = true;

    $("file").disabled = true;

    try {


        // STEP 1: Request presigned S3 URL

        uploadStage(
            "1 / 3 · Preparing secure upload…"
        );

        const r = await post(

            "/api/documents/uploads",

            {
                filename: f.name
            }

        );


        // STEP 2: Upload document to S3

        uploadStage(
            "2 / 3 · Uploading to Amazon S3…"
        );

        const up = await fetch(

            r.upload_url,

            {

                method: "PUT",

                headers: r.headers,

                body: f

            }

        );

        if (!up.ok) {

            throw new Error(
                `S3 upload failed (${up.status})`
            );
        }


        // STEP 3: Extract text, generate OpenAI
        // embeddings and store vectors in Pinecone

        uploadStage(
            "3 / 3 · Extracting text and indexing…"
        );

        const done = await post(

            "/api/documents/complete",

            {
                document_id: r.document_id
            }

        );


        // Verify document status

        if (done.status === "ready") {

            uploadStage(
                "Document indexed successfully."
            );

            toast(
                "Document ready for search"
            );

            $("uploadForm").reset();

            $("fileName").textContent =
                "No file selected";

        } else {

            uploadStage(

                `Document status: ${done.status || "unknown"}. ` +

                "Refresh to check progress."

            );

            toast(
                "Upload completed; indexing is not confirmed."
            );
        }

    } catch (err) {

        uploadStage(
            "Upload or ingestion failed. Check document status."
        );

        toast(err.message, true);

    } finally {

        uploading = false;

        $("uploadButton").disabled = false;

        $("file").disabled = false;

        await loadDocs();
    }
};


// ============================================================
// HUMAN-IN-THE-LOOP APPROVALS
// ============================================================

async function loadApprovals() {

    const version = ++approvalVersion;

    const root = $("approvalList");

    root.textContent = "Loading approvals…";

    $("approvalSummary").textContent = "";

    try {

        const r = await api("/api/approvals");

        if (version !== approvalVersion) return;

        if (!Array.isArray(r.approvals)) {

            throw new Error(
                "Invalid approvals response"
            );
        }

        const approvals = r.approvals;


        // Approval summary

        $("approvalSummary").textContent =

            `${approvals.filter(
                a => a.status === "pending"
            ).length} pending · ` +

            `${approvals.length} total (latest 100)`;

        root.replaceChildren();


        // Empty state

        if (!approvals.length) {

            root.append(

                node(
                    "div",
                    "empty-state",
                    "No approval requests yet."
                )

            );

            return;
        }


        // Render approval cards

        for (const a of approvals) {

            const card = node(
                "article",
                "approval-card"
            );

            const head = node(
                "div",
                "approval-header"
            );

            head.append(

                node(
                    "strong",
                    "",
                    a.question
                ),

                badge(a.status)

            );

            card.append(

                head,

                node(
                    "p",
                    "",
                    `Requested by ${a.requester} · ` +
                    `${dateLabel(a.created_at)}`
                )

            );


            // Pending approval actions

            if (a.status === "pending") {

                const actions = node(
                    "div",
                    "approval-actions"
                );

                const buttons = [];

                for (const [label, approve] of [

                    ["Approve", true],

                    ["Reject", false]

                ]) {

                    const b = action(

                        label,

                        async () => {

                            const confirmed = confirm(

                                `${label} this request? ` +

                                "This records a decision only " +

                                "and executes no action."

                            );

                            if (!confirmed) return;

                            buttons.forEach(
                                x => x.disabled = true
                            );

                            try {

                                const result = await post(

                                    `/api/approvals/${encodeURIComponent(a.id)}/decision`,

                                    {
                                        approve
                                    }

                                );

                                toast(

                                    `Request ${result.status}. ` +

                                    "No action executed."

                                );

                                await loadApprovals();

                            } catch (e) {

                                toast(
                                    e.message,
                                    true
                                );

                                buttons.forEach(
                                    x => x.disabled = false
                                );
                            }
                        },

                        approve

                            ? "approve-button"

                            : "reject-button"
                    );

                    buttons.push(b);

                    actions.append(b);
                }

                card.append(actions);

            } else {

                // Previously reviewed approvals

                card.append(

                    node(
                        "p",
                        "",

                        `Reviewed by ${a.reviewer || "unknown"} · ` +

                        `${dateLabel(a.reviewed_at)} · ` +

                        "No action executed"
                    )

                );
            }

            root.append(card);
        }

    } catch (e) {

        if (version === approvalVersion) {

            root.replaceChildren(

                node(
                    "div",
                    "error-text",

                    `Unable to load approvals: ${e.message}`
                )

            );
        }
    }
}


$("refreshApprovals").onclick = loadApprovals;


// ============================================================
// METRICS CARD
// ============================================================

function metric(label, value) {

    const el = node(
        "div",
        "metric-card"
    );

    el.append(

        node(
            "span",
            "",
            label
        ),

        node(
            "strong",
            "",
            value
        )

    );

    return el;
}


// ============================================================
// ADMIN DASHBOARD METRICS
// ============================================================

async function loadMetrics() {

    const version = ++metricsVersion;

    const root = $("metrics");

    const guard = $("guardrailMetrics");

    root.textContent = "Loading metrics…";

    guard.textContent = "Loading guardrail events…";


    // Fetch both metric endpoints concurrently

    const [m, g] = await Promise.allSettled([

        api("/api/admin/metrics"),

        api("/api/admin/guardrails")

    ]);

    if (version !== metricsVersion) return;


    // DOCUMENT AND FEEDBACK METRICS

    if (m.status === "fulfilled") {

        const docs = m.value.documents || [];

        const fb = m.value.feedback || [];

        const count = (rows, key, value) =>

            rows.filter(

                x => String(x[key]) === String(value)

            ).reduce(

                (n, x) => n + Number(x.total || 0),

                0
            );

        root.replaceChildren(

            metric(

                "Total documents",

                docs.reduce(

                    (n, x) => n + Number(x.total || 0),

                    0
                )

            ),

            metric(

                "Ready documents",

                count(docs, "status", "ready")

            ),

            metric(

                "Failed documents",

                count(docs, "status", "failed")

            ),

            metric(

                "Helpful feedback",

                count(fb, "rating", 1)

            )
        );

    } else {

        root.replaceChildren(

            node(

                "div",

                "error-text",

                m.reason.message
            )

        );
    }


    // GUARDRAIL METRICS

    if (g.status === "fulfilled") {

        const events = g.value.events || [];

        guard.replaceChildren();

        for (const [key, label] of [

            [
                "guardrail_input_blocked",
                "Input requests blocked"
            ],

            [
                "guardrail_output_blocked",
                "Responses blocked"
            ]

        ]) {

            const row = node(
                "div",
                "event-row"
            );

            row.append(

                node(
                    "span",
                    "",
                    label
                ),

                node(

                    "strong",

                    "",

                    events.filter(

                        x => x.action === key

                    ).reduce(

                        (n, x) => n + Number(x.total || 0),

                        0
                    )
                )
            );

            guard.append(row);
        }

        guard.append(

            node(

                "p",

                "summary",

                "Deterministic demo guardrails"
            )

        );

    } else {

        guard.replaceChildren(

            node(

                "div",

                "error-text",

                g.reason.message
            )

        );
    }
}


$("refreshMetrics").onclick = loadMetrics;


// ============================================================
// APPLICATION INITIALIZATION
// ============================================================

updateCount();

restoreHistory();