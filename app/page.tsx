"use client";

import { useMemo, useState } from "react";

type Decision = "GO" | "NO_GO" | "ASK_MORE";

type AnalyzeResponse = {
  score: number;
  decision: Decision;
  reasons: string[];
  suggested_reply: string;
  signals?: string[];
  meta?: Record<string, any>;
};

const API_BASE = process.env.NEXT_PUBLIC_BORIS_API_BASE_URL?.replace(/\/$/, "") || "";

function decisionLabel(decision: Decision) {
  if (decision === "GO") return "✅ GO";
  if (decision === "ASK_MORE") return "🟡 ASK MORE";
  return "❌ NO GO";
}

export default function Page() {
  const [message, setMessage] = useState("");
  const [context, setContext] = useState("freelance web");
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [data, setData] = useState<AnalyzeResponse | null>(null);

  const canSubmit = useMemo(() => message.trim().length >= 10 && !loading, [message, loading]);

  async function onAnalyze() {
    setErr(null);
    setData(null);

    if (!API_BASE) {
      setErr("Missing NEXT_PUBLIC_BORIS_API_BASE_URL. Set it in .env.local.");
      return;
    }

    setLoading(true);
    try {
      const res = await fetch(`${API_BASE}/analyze`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ message, context }),
      });

      if (!res.ok) {
        const txt = await res.text();
        throw new Error(`API error ${res.status}: ${txt}`);
      }

      const json = (await res.json()) as AnalyzeResponse;
      setData(json);
    } catch (e: any) {
      setErr(e?.message || "Unknown error");
    } finally {
      setLoading(false);
    }
  }

  async function copy(text: string) {
    try {
      await navigator.clipboard.writeText(text);
    } catch {
      // ignore
    }
  }

  return (
    <main style={{ maxWidth: 900, margin: "0 auto", padding: 24, fontFamily: "ui-sans-serif, system-ui" }}>
      <h1 style={{ fontSize: 28, fontWeight: 800, marginBottom: 6 }}>Boris — Client Message Analyzer</h1>
      <p style={{ marginTop: 0, marginBottom: 18, opacity: 0.8 }}>
        Paste a client message. Get a clear decision, reasons, and a reply you can send.
      </p>

      <div style={{ display: "grid", gap: 12 }}>
        <label style={{ display: "grid", gap: 6 }}>
          <span style={{ fontWeight: 600 }}>Context (optional)</span>
          <input
            value={context}
            onChange={(e) => setContext(e.target.value)}
            placeholder="e.g., freelance web / design / agency"
            style={{
              padding: "10px 12px",
              borderRadius: 10,
              border: "1px solid #ddd",
              outline: "none",
            }}
          />
        </label>

        <label style={{ display: "grid", gap: 6 }}>
          <span style={{ fontWeight: 600 }}>Client message</span>
          <textarea
            value={message}
            onChange={(e) => setMessage(e.target.value)}
            placeholder="Paste the client email/DM here..."
            rows={10}
            style={{
              padding: "12px",
              borderRadius: 12,
              border: "1px solid #ddd",
              outline: "none",
              resize: "vertical",
            }}
          />
        </label>

        <div style={{ display: "flex", gap: 10, alignItems: "center" }}>
          <button
            onClick={onAnalyze}
            disabled={!canSubmit}
            style={{
              padding: "10px 14px",
              borderRadius: 12,
              border: "1px solid #111",
              background: canSubmit ? "#111" : "#999",
              color: "white",
              cursor: canSubmit ? "pointer" : "not-allowed",
              fontWeight: 700,
            }}
          >
            {loading ? "Analyzing..." : "Analyze"}
          </button>

          <button
            onClick={() => {
              setMessage("");
              setData(null);
              setErr(null);
            }}
            style={{
              padding: "10px 14px",
              borderRadius: 12,
              border: "1px solid #ddd",
              background: "white",
              cursor: "pointer",
              fontWeight: 600,
            }}
          >
            Clear
          </button>

          <div style={{ opacity: 0.7, fontSize: 13 }}>
            API: <code>{API_BASE || "(not set)"}</code>
          </div>
        </div>

        {err && (
          <div style={{ padding: 12, borderRadius: 12, border: "1px solid #f3c2c2", background: "#fff5f5" }}>
            <b>Error:</b> {err}
          </div>
        )}

        {data && (
          <div style={{ padding: 16, borderRadius: 16, border: "1px solid #e5e5e5", background: "white" }}>
            <div style={{ display: "flex", justifyContent: "space-between", gap: 12, flexWrap: "wrap" }}>
              <div>
                <div style={{ fontSize: 13, opacity: 0.7 }}>Score</div>
                <div style={{ fontSize: 34, fontWeight: 800 }}>{data.score} / 100</div>
              </div>

              <div>
                <div style={{ fontSize: 13, opacity: 0.7 }}>Decision</div>
                <div style={{ fontSize: 22, fontWeight: 800 }}>{decisionLabel(data.decision)}</div>
              </div>
            </div>

            <hr style={{ margin: "16px 0", border: 0, borderTop: "1px solid #eee" }} />

            <div style={{ display: "grid", gap: 10 }}>
              <div>
                <div style={{ fontWeight: 800, marginBottom: 6 }}>Reasons</div>
                <ul style={{ margin: 0, paddingLeft: 18 }}>
                  {data.reasons?.map((r, i) => (
                    <li key={i} style={{ marginBottom: 6 }}>
                      {r}
                    </li>
                  ))}
                </ul>
              </div>

              <div>
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 10 }}>
                  <div style={{ fontWeight: 800 }}>Suggested reply</div>
                  <button
                    onClick={() => copy(data.suggested_reply)}
                    style={{
                      padding: "6px 10px",
                      borderRadius: 10,
                      border: "1px solid #ddd",
                      background: "white",
                      cursor: "pointer",
                      fontWeight: 600,
                      fontSize: 12,
                    }}
                  >
                    Copy
                  </button>
                </div>
                <textarea
                  readOnly
                  value={data.suggested_reply}
                  rows={6}
                  style={{
                    width: "100%",
                    marginTop: 8,
                    padding: 12,
                    borderRadius: 12,
                    border: "1px solid #ddd",
                    resize: "vertical",
                  }}
                />
              </div>

              {/* Optional debug */}
              {data.meta && (
                <details style={{ marginTop: 6 }}>
                  <summary style={{ cursor: "pointer", opacity: 0.75 }}>Debug</summary>
                  <pre style={{ whiteSpace: "pre-wrap", fontSize: 12, marginTop: 10 }}>
                    {JSON.stringify({ signals: data.signals, meta: data.meta }, null, 2)}
                  </pre>
                </details>
              )}
            </div>
          </div>
        )}
      </div>
    </main>
  );
}
