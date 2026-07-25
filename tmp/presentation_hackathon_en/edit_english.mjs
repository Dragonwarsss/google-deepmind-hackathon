import fs from "node:fs/promises";
import {
  FileBlob,
  PresentationFile,
} from "@oai/artifact-tool";

const TMP =
  "/Users/mehdi/Documents/Google Deepmind/tmp/presentation_hackathon_en";
const SOURCE = `${TMP}/template-starter.pptx`;
const FINAL =
  "/Users/mehdi/Documents/Google Deepmind/Local_Knowledge_Search_Hackathon_EN.pptx";
const PREVIEW = `${TMP}/final-preview`;
const LAYOUT = `${TMP}/final-layout`;

const translations = [
  {
    shapes: {
      "cover-subtitle":
        "All your knowledge, instantly findable.\nNothing leaves your Mac.",
    },
    notes:
      "Open on a simple promise: instantly recover what you already know without surrendering your data.\n\n[Sources]\n- README.md — product summary and local-first guarantee\n- AGENTS.md §1 — product mission and scope\n- Hero illustration generated with OpenAI image generation; prompt recorded in tmp/presentation_hackathon/source-notes.txt\n[/Sources]",
  },
  {
    shapes: {
      "slide-2-title": "The answers are already on your Mac.",
      "text-42-142":
        "The problem isn’t missing information.\nIt’s reaching the right fragment at the right moment.",
      "text-70-426": "DISPERSED",
      "text-70-480":
        "PDFs, notes, Markdown files, and decks live across disconnected folders.",
      "text-480-426": "SENSITIVE",
      "text-480-480":
        "Personal and work context should never be shipped to a cloud.",
      "text-890-426": "INVISIBLE",
      "text-890-480":
        "Local agents can only act when sources are searchable and traceable.",
    },
    notes:
      "Set up the tension: the product does not create another document base; it makes the existing one immediately usable.\n\n[Sources]\n- AGENTS.md §1 — supported local file scope\n- AGENTS.md §9 — privacy, security, and operational safeguards\n[/Sources]",
  },
  {
    shapes: {
      "slide-3-title": "One search, from shortcut to source.",
      "text-42-128":
        "The same gesture for keyboard or voice. The same service to rank and open.",
      "text-42-342": "01 · TRIGGER",
      "text-42-492": "The Spotlight panel appears on the active display.",
      "text-452-342": "02 · SEARCH",
      "text-452-394": "Type or speak",
      "text-452-492": "Top-10 results; stale requests are cancelled.",
      "text-862-342": "03 · ACT",
      "text-862-394": "Open the source",
      "text-862-492":
        "Only source_id crosses the API.\nThe server revalidates the path.",
    },
    notes:
      "Demo the three gestures in under one minute. Emphasize that the client never sends an arbitrary path.\n\n[Sources]\n- README.md — native macOS app and shortcut behavior\n- AGENTS.md §8.3 — Spotlight overlay, voice input, source_id opening\n[/Sources]",
  },
  {
    shapes: {
      "slide-4-title": "The technical stack keeps the demo simple.",
      "text-42-124":
        "A local, versioned, rebuildable pipeline. Original files remain the only source of truth.",
      "text-60-312": "Approved\nfolders",
      "text-60-400": "Consent\n+ FSEvents",
      "text-302-312": "Extract\n+ chunk",
      "text-302-400": "PDF · TXT\nMD · PPTX",
      "text-544-312": "Index\nlocally",
      "text-544-400": "SQLite · ES\nLocal Ollama",
      "text-786-312": "Fuse\nranks",
      "text-786-400": "BM25 + kNN\n→ RRF",
      "text-1028-312": "Serve\nthe result",
      "text-1028-400": "SwiftUI\nREST · MCP",
      "text-42-524": "TRUST BOUNDARY",
      "text-300-518":
        "loopback only  ·  secrets in Keychain  ·  derived, rebuildable indexes",
    },
    notes:
      "Walk through the architecture from left to right. The key point: REST, MCP, and the native interface share the same search application service.\n\n[Sources]\n- AGENTS.md §3 — architecture and dependency direction\n- AGENTS.md §3.2 — runtime components\n- AGENTS.md §7.3 — hybrid ranking\n[/Sources]",
  },
  {
    shapes: {
      "slide-5-title": "BM25 + kNN: exact terms and the right meaning.",
      "text-42-126":
        "Two branches, the same filters, one stable source-oriented list.",
      "text-220-286": "Exact term\nproper nouns\nbusiness jargon",
      "text-68-436": "SEMANTIC",
      "text-220-458": "Nearby meaning\nmultilingual\nrephrasing",
      "text-580-436": "reciprocal ranks",
      "text-964-350": "RESULTS",
      "text-964-430": "best chunk\n+ supporting refs",
      "text-42-590":
        "Result: a relevant file wins neither through repetition nor vague similarity.",
    },
    notes:
      "Explain the false trade-off we avoid: lexical precision and semantic understanding are fused rather than placed in competition.\n\n[Sources]\n- AGENTS.md §7.3 — BM25 + approximate kNN + Reciprocal Rank Fusion\n- backend/src/local_knowledge/application/ranking.py\n- backend/src/local_knowledge/application/search/service.py\n[/Sources]",
  },
  {
    shapes: {
      "slide-6-title": "Privacy is a system boundary.",
      "text-42-225": "Zero data\nleaves the\nmachine.",
      "text-42-490":
        "No telemetry. No cloud fallback. No arbitrary path to open.",
      "text-510-244": "CONSENT",
      "text-742-240": "No folder is read before explicit approval.",
      "text-742-340":
        "REST, Elasticsearch, and Ollama remain on 127.0.0.1.",
      "text-742-440":
        "Tokens and credentials live in Keychain, never in files.",
      "text-510-544": "OPEN",
      "text-742-540":
        "The server resolves a source_id, revalidates the path, and blocks escapes.",
    },
    notes:
      "Present privacy as an observable property of the architecture, not a marketing statement.\n\n[Sources]\n- AGENTS.md §5.1 — consent and defaults\n- AGENTS.md §8.1–8.2 — authenticated loopback REST/MCP and safe open_source\n- AGENTS.md §9 — privacy and security release blockers\n[/Sources]",
  },
  {
    shapes: {
      "slide-7-title": "This is no longer a mockup: the core is shipped.",
      "text-42-126":
        "Backend, indexing, retrieval, APIs, MCP, and the macOS client have production code and cited tests in the ledger.",
      "text-70-447": "capabilities",
      "text-70-516": "marked “Implemented” in the ledger",
      "text-480-447": "formats",
      "text-890-516": "embeddinggemma, local and normalized",
    },
    notes:
      "The number 17 is the count of Implemented rows in the ledger, from governance through voice input. Do not present it as a usage KPI.\n\n[Sources]\n- AGENTS.md §11 — feature ledger, 17 Implemented capability rows\n- AGENTS.md §1 — four supported file formats\n- AGENTS.md §3.2 and §7.1 — embeddinggemma, 768 dimensions\n[/Sources]",
  },
  {
    shapes: {
      "slide-8-title": "One engine, two experiences.",
      "text-42-126":
        "Human and agent interfaces share the same search, ranking, and opening rules.",
      "text-72-292": "FOR PEOPLE",
      "text-72-340": "Native SwiftUI",
      "text-72-410":
        "Global shortcut\nkeyboard or voice search\nstatus menu bar\nopen in one gesture",
      "text-708-292": "FOR AGENTS",
      "text-708-340": "Local MCP",
      "text-708-410":
        "search_local_knowledge\nget_source_context\nlist_recent_sources\nexplicit open_source",
      "text-560-220": "SAME SERVICE",
    },
    notes:
      "This is a multiplier: every search-service improvement immediately benefits the macOS client, REST, and MCP.\n\n[Sources]\n- AGENTS.md §3.1 — shared application interfaces\n- AGENTS.md §8.2 — exact initial MCP tool set\n- AGENTS.md §8.3 — native macOS client\n[/Sources]",
  },
  {
    shapes: {
      "slide-9-title": "Why this prototype can win.",
      "text-42-128":
        "It combines immediate usefulness, real security discipline, and a clear path to agentic use.",
      "text-42-352": "Local end to end",
      "text-42-468":
        "Embeddings, voice, and queries all stay on the device.",
      "text-452-352": "One ranking truth",
      "text-452-468":
        "REST, MCP, and UI return the same stable order, traceable to each chunk.",
      "text-862-352": "Native and agent-ready",
      "text-862-468":
        "The macOS shortcut serves people.\nMCP gives agents the same context.",
    },
    notes:
      "Summarize the differentiation without repeating the feature list: structural privacy, product consistency, and a dual people-agent channel.\n\n[Sources]\n- AGENTS.md §7.3 — stable shared ranking\n- AGENTS.md §8 — REST/MCP/macOS interfaces\n- AGENTS.md §9 — on-device privacy constraints\n[/Sources]",
  },
  {
    shapes: {
      "slide-10-title": "After the hackathon: industrialize the promise.",
      "text-42-130":
        "The ledger clearly separates what is ready, what needs packaging, and what remains an extension.",
      "text-42-342": "01 · TODAY",
      "text-42-394": "End-to-end demo",
      "text-42-492":
        "Indexing, hybrid retrieval, REST, MCP, macOS overlay, and local voice.",
      "text-452-342": "02 · NEXT STEP",
      "text-452-394": "Production packaging",
      "text-452-492":
        "launchd, signing, notarization, installation, and update lifecycle.",
      "text-862-342": "03 · EXTENSIONS",
      "text-862-394": "More knowledge",
      "text-862-492":
        "OCR, web pages, browser extension, and explicit new connectors.",
    },
    notes:
      "Present the roadmap as an industrialization sequence, not as capabilities that are already shipped.\n\n[Sources]\n- AGENTS.md §11 — Deferred: launchd packaging, signing/notarization, OCR, web ingestion, browser extension/UI\n[/Sources]",
  },
  {
    shapes: {
      "closing-message":
        "Your Mac becomes a\nprivate, instant,\nactionable memory.",
      "text-42-586": "Next step: production packaging + user pilot.",
    },
    notes:
      "Return to the opening promise. The ask is concrete: turn the demo into a distributable build and test it with a small pilot.\n\n[Sources]\n- README.md — current build flow\n- AGENTS.md §11 — deferred production packaging work\n[/Sources]",
  },
];

const presentation = await PresentationFile.importPptx(
  await FileBlob.load(SOURCE),
);

if (presentation.slides.items.length !== translations.length) {
  throw new Error(
    `Expected ${translations.length} slides, found ${presentation.slides.items.length}`,
  );
}

for (const [index, translation] of translations.entries()) {
  const slide = presentation.slides.items[index];
  const shapesByName = new Map(
    slide.shapes.items
      .filter((shape) => shape.name)
      .map((shape) => [shape.name, shape]),
  );
  for (const [name, text] of Object.entries(translation.shapes)) {
    const shape = shapesByName.get(name);
    if (!shape) {
      throw new Error(`Missing shape "${name}" on slide ${index + 1}`);
    }
    shape.text = text;
  }
  slide.speakerNotes.textFrame.setText(translation.notes);
}

await fs.mkdir(PREVIEW, { recursive: true });
await fs.mkdir(LAYOUT, { recursive: true });

for (const [index, slide] of presentation.slides.items.entries()) {
  const stem = `final-slide-${String(index + 1).padStart(2, "0")}`;
  const png = await presentation.export({ slide, format: "png", scale: 1 });
  await fs.writeFile(
    `${PREVIEW}/${stem}.png`,
    new Uint8Array(await png.arrayBuffer()),
  );
  const layout = await slide.export({ format: "layout" });
  await fs.writeFile(`${LAYOUT}/${stem}.layout.json`, await layout.text());
}

const inspect = await presentation.inspect({
  kind: "slide,textbox,shape,image,notes,layout",
  include:
    "id,slide,name,title,text,textPreview,textChars,textLines,bbox,bboxUnit,isPlaceholder,alt",
  maxChars: 1000000,
});
await fs.writeFile(`${TMP}/final-inspect.ndjson`, inspect.ndjson);

const pptx = await PresentationFile.exportPptx(presentation);
await pptx.save(FINAL);
console.log(`Saved ${FINAL}`);
