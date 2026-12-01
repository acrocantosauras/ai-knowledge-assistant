import { describe, it, expect, afterEach, vi } from "vitest";
import { askQuestionStream, createConversation, uploadDocument } from "../api";

const respond = (body: unknown, status: number) =>
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => new Response(JSON.stringify(body), { status })),
  );

const invalid = {
  detail: [
    {
      type: "string_too_long",
      loc: ["body", "question"],
      msg: "String should have at most 2000 characters",
    },
  ],
};

afterEach(() => vi.unstubAllGlobals());

describe("API error messages", () => {
  it.each([
    ["chat", () => askQuestionStream("q")],
    ["JSON requests", () => createConversation("t")],
    ["uploads", () => uploadDocument(new File(["x"], "a.txt"))],
  ])("are readable for validation errors from %s", async (_name, call) => {
    respond(invalid, 422);

    await expect(call()).rejects.toThrow(
      "question: String should have at most 2000 characters",
    );
  });

  it("keeps plain messages as they are", async () => {
    respond({ detail: "Request is too large." }, 413);

    await expect(createConversation("t")).rejects.toThrow(
      "Request is too large.",
    );
  });
});
