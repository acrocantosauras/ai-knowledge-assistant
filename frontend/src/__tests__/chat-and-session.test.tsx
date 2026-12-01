import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import {
  render,
  screen,
  fireEvent,
  waitFor,
  cleanup,
} from "@testing-library/react";
import App from "../App";
import ChatPage from "../pages/ChatPage";

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });

const sse = (events: object[]) =>
  new Response(events.map((e) => `data: ${JSON.stringify(e)}\n\n`).join(""), {
    headers: { "Content-Type": "text/event-stream" },
  });

const answerEvents = (conversationId: string, text: string) => [
  {
    type: "sources",
    conversation_id: conversationId,
    sources: [
      {
        document_id: "d1",
        chunk_id: "c1",
        content_preview: "preview",
        score: null,
      },
    ],
  },
  {
    type: "answer",
    conversation_id: conversationId,
    content: text,
    is_final: true,
  },
];

const emptyList = { conversations: [], total: 0, limit: 50, offset: 0 };

beforeEach(() => {
  localStorage.clear();
  window.history.pushState({}, "", "/");
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function stubChatApi() {
  const asked: Array<{ question: string; conversation_id?: string }> = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init?: RequestInit) => {
      if (url.endsWith("/qa/ask/stream")) {
        asked.push(JSON.parse(String(init?.body)));
        return sse(answerEvents("conv-1", `answer ${asked.length}`));
      }
      return json(emptyList);
    }),
  );
  return asked;
}

async function send(question: string) {
  const box = await screen.findByPlaceholderText("Ask a question...");
  await waitFor(() => expect(box).not.toBeDisabled());
  fireEvent.change(box, { target: { value: question } });
  fireEvent.keyDown(box, { key: "Enter" });
}

describe("chat", () => {
  it("sends follow-ups to the conversation the first answer created", async () => {
    const asked = stubChatApi();
    render(<ChatPage />);

    await send("first");
    await screen.findByText("answer 1");
    await send("second");
    await screen.findByText("answer 2");

    expect(asked[0].conversation_id).toBeUndefined();
    expect(asked[1].conversation_id).toBe("conv-1");
  });

  it("starts a new conversation after New Chat", async () => {
    const asked = stubChatApi();
    render(<ChatPage />);

    await send("first");
    await screen.findByText("answer 1");
    fireEvent.click(screen.getByText("+ New Chat"));
    await send("unrelated");
    await screen.findByText("answer 2");

    expect(asked[1].conversation_id).toBeUndefined();
  });

  it("does not let an unfinished answer leak into a new chat", async () => {
    const asked: Array<{ conversation_id?: string }> = [];
    let finishFirstAnswer = () => {};
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string, init?: RequestInit) => {
        if (!url.endsWith("/qa/ask/stream")) return json(emptyList);
        asked.push(JSON.parse(String(init?.body)));
        if (asked.length > 1) return sse(answerEvents("conv-2", "fresh answer"));
        const stream = new ReadableStream<Uint8Array>({
          start(controller) {
            finishFirstAnswer = () => {
              const text = answerEvents("conv-1", "stale answer")
                .map((e) => `data: ${JSON.stringify(e)}

`)
                .join("");
              controller.enqueue(new TextEncoder().encode(text));
              controller.close();
            };
          },
        });
        return new Response(stream);
      }),
    );
    render(<ChatPage />);

    await send("slow question");
    await waitFor(() => expect(asked).toHaveLength(1));
    fireEvent.click(screen.getByText("+ New Chat"));
    finishFirstAnswer(); // arrives after the user has moved on
    await send("new topic");
    await screen.findByText("fresh answer");

    expect(screen.queryByText("stale answer")).toBeNull();
    expect(asked[1].conversation_id).toBeUndefined();
  });

  it("keeps each answer's sources attached to its message", async () => {
    stubChatApi();
    render(<ChatPage />);

    await send("first");
    await screen.findByText("answer 1");
    await send("second");
    await screen.findByText("answer 2");

    expect(screen.getAllByText(/📎 Source 1/)).toHaveLength(2);
  });
});

describe("expired session", () => {
  it.each(["/", "/documents", "/chat", "/preferences"])(
    "returns to the sign-in page from %s when the server rejects the token",
    async (path) => {
      localStorage.setItem("token", "expired");
      window.history.pushState({}, "", path);
      vi.stubGlobal(
        "fetch",
        vi.fn(async () =>
          json({ detail: "Invalid authentication credentials" }, 401),
        ),
      );

      render(<App />);

      await waitFor(() => expect(window.location.pathname).toBe("/login"));
      expect(screen.queryByText("Sign out")).toBeNull();
      expect(localStorage.getItem("token")).toBeNull();
    },
  );

  it("keeps showing the error for a wrong password", async () => {
    window.history.pushState({}, "", "/login");
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => json({ detail: "Invalid email or password." }, 401)),
    );
    const { container } = render(<App />);

    fireEvent.change(container.querySelector('input[type="email"]')!, {
      target: { value: "a@example.com" },
    });
    fireEvent.change(container.querySelector('input[type="password"]')!, {
      target: { value: "wrong-password" },
    });
    fireEvent.submit(container.querySelector("form")!);

    await screen.findByText("Invalid email or password.");
    expect(window.location.pathname).toBe("/login");
  });

  it("sends a visitor without a token to the sign-in page", async () => {
    window.history.pushState({}, "", "/documents");
    vi.stubGlobal("fetch", vi.fn(async () => json({}, 401)));

    render(<App />);

    await waitFor(() => expect(window.location.pathname).toBe("/login"));
  });
});
