import fs from "node:fs/promises";
import {
  Presentation,
  PresentationFile,
} from "@oai/artifact-tool";

const W = 1280;
const H = 720;
const OUT = "/Users/mehdi/Documents/Google Deepmind/Local_Knowledge_Search_Hackathon.pptx";
const BUILD = "/Users/mehdi/Documents/Google Deepmind/tmp/presentation_hackathon";
const RENDER = `${BUILD}/rendered`;
const HERO = `${BUILD}/assets/local_knowledge_hero.png`;

const C = {
  white: "#FFFFFF",
  warm: "#FAF9F6",
  ink: "#0B0D12",
  muted: "#5E6472",
  lightMuted: "#8A909E",
  panel: "#F0F1F3",
  panel2: "#E7E9ED",
  rule: "#B8BCC4",
  accent: "#3D8DFF",
  accentLight: "#DDEBFF",
  accentPale: "#EEF5FF",
  dark: "#131720",
};

const FONT = "Helvetica Neue";

async function writeBlob(path, blob) {
  await fs.writeFile(path, new Uint8Array(await blob.arrayBuffer()));
}

async function readImageBlob(path) {
  const bytes = await fs.readFile(path);
  return bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength);
}

function addText(
  slide,
  text,
  x,
  y,
  w,
  h,
  size,
  color = C.ink,
  bold = false,
  options = {},
) {
  const box = slide.shapes.add({
    geometry: "textbox",
    name: options.name ?? `text-${Math.round(x)}-${Math.round(y)}`,
    position: { left: x, top: y, width: w, height: h },
    fill: "none",
    line: { style: "solid", fill: "none", width: 0 },
  });
  box.text = text;
  box.text.style = {
    fontSize: size,
    bold,
    color,
    typeface: FONT,
    alignment: options.alignment ?? "left",
    verticalAlignment: options.verticalAlignment ?? "top",
  };
  return box;
}

function addRect(
  slide,
  x,
  y,
  w,
  h,
  fill = C.panel,
  lineFill = "none",
  lineWidth = 0,
  name = "panel",
  round = false,
) {
  return slide.shapes.add({
    geometry: round ? "roundRect" : "rect",
    name,
    position: { left: x, top: y, width: w, height: h },
    fill,
    line: { style: "solid", fill: lineFill, width: lineWidth },
  });
}

function addCircle(slide, x, y, d, fill = C.ink, name = "dot") {
  return slide.shapes.add({
    geometry: "ellipse",
    name,
    position: { left: x, top: y, width: d, height: d },
    fill,
    line: { style: "solid", fill: "none", width: 0 },
  });
}

function addRule(slide, x, y, w, color = C.rule, width = 1, name = "rule") {
  return slide.shapes.add({
    geometry: "straightConnector1",
    name,
    position: { left: x, top: y, width: w, height: 0.01 },
    fill: "none",
    line: { style: "solid", fill: color, width },
  });
}

function addTitle(slide, title, index, options = {}) {
  addText(
    slide,
    title,
    42,
    options.top ?? 34,
    options.width ?? 1196,
    options.height ?? 100,
    options.size ?? 50,
    options.color ?? C.ink,
    true,
    { name: `slide-${index}-title` },
  );
}

function addFooter(slide, index, label = "LOCAL KNOWLEDGE SEARCH") {
  addText(
    slide,
    label,
    42,
    667,
    300,
    20,
    12,
    C.lightMuted,
    true,
    { name: `slide-${index}-footer-label`, verticalAlignment: "bottom" },
  );
  addText(
    slide,
    String(index).padStart(2, "0"),
    1170,
    662,
    68,
    24,
    13,
    C.lightMuted,
    false,
    {
      name: `slide-${index}-footer-number`,
      alignment: "right",
      verticalAlignment: "bottom",
    },
  );
}

function addNotes(slide, talkTrack, sources) {
  const lines = [
    talkTrack,
    "",
    "[Sources]",
    ...sources.map((source) => `- ${source}`),
    "[/Sources]",
  ];
  slide.speakerNotes.textFrame.setText(lines.join("\n"));
}

function addStage(slide, x, number, label, title, body, accent = false) {
  addCircle(slide, x, 302, 14, accent ? C.accent : C.ink, `stage-${number}-dot`);
  addText(slide, `${number} · ${label}`, x, 342, 300, 34, 20, accent ? C.accent : C.muted, true);
  addText(slide, title, x, 394, 326, 82, 31, C.ink, true);
  addText(slide, body, x, 492, 326, 98, 21, C.muted, false);
}

function addRow(slide, x, y, w, label, body, accent = false) {
  addRule(slide, x, y, w, accent ? C.accent : C.rule, accent ? 3 : 1);
  addText(slide, label, x, y + 18, 220, 30, 20, accent ? C.accent : C.ink, true);
  addText(slide, body, x + 232, y + 14, w - 232, 58, 21, C.muted, false);
}

const deck = Presentation.create({
  slideSize: { width: W, height: H },
});

// Slide 1 — cover-image-field, adapted from Codex Grid slide 08.
{
  const slide = deck.slides.add();
  slide.background.fill = C.warm;
  const heroBytes = await readImageBlob(HERO);
  slide.images.add({
    blob: heroBytes,
    contentType: "image/png",
    alt: "Illustration conceptuelle de documents locaux orbitant autour d’une recherche, sur un bureau contenu dans le Mac",
    fit: "cover",
    position: { left: 0, top: 0, width: W, height: H },
    geometry: "rect",
  });
  addText(slide, "HACKATHON · 2026", 54, 46, 280, 28, 16, C.muted, true);
  addText(
    slide,
    "Local\nKnowledge\nSearch",
    54,
    164,
    525,
    292,
    72,
    C.ink,
    true,
    { name: "cover-title" },
  );
  addText(
    slide,
    "Toute votre connaissance, trouvable.\nRien ne quitte le Mac.",
    58,
    500,
    510,
    88,
    28,
    C.ink,
    false,
    { name: "cover-subtitle" },
  );
  addRule(slide, 56, 616, 170, C.accent, 5, "cover-accent");
  addNotes(
    slide,
    "Ouvrir sur une promesse simple : retrouver instantanément ce que l’on sait déjà, sans céder ses données.",
    [
      "README.md — product summary and local-first guarantee",
      "AGENTS.md §1 — product mission and scope",
      "Hero illustration generated with OpenAI image generation; prompt recorded in tmp/presentation_hackathon/source-notes.txt",
    ],
  );
}

// Slide 2 — large message with three callouts, adapted from slide 09.
{
  const slide = deck.slides.add();
  slide.background.fill = C.white;
  addTitle(slide, "Les bonnes réponses sont déjà sur le Mac.", 2, {
    height: 72,
    size: 52,
  });
  addText(
    slide,
    "Le vrai problème n’est pas le manque d’information.\nC’est l’accès au bon fragment, au bon moment.",
    42,
    142,
    950,
    110,
    34,
    C.muted,
    false,
  );
  const xs = [42, 452, 862];
  const callouts = [
    ["DISPERSÉE", "PDF, notes, Markdown et présentations vivent dans des dossiers séparés."],
    ["SENSIBLE", "Le contexte personnel et professionnel ne devrait pas partir vers un cloud."],
    ["INVISIBLE", "Les agents locaux ne peuvent agir que si les sources sont trouvables et traçables."],
  ];
  for (let i = 0; i < callouts.length; i += 1) {
    addRect(slide, xs[i], 346, 376, 280, i === 1 ? C.accentPale : C.panel, "none", 0, `problem-${i + 1}`, true);
    addText(slide, `0${i + 1}`, xs[i] + 28, 372, 70, 28, 16, i === 1 ? C.accent : C.muted, true);
    addText(slide, callouts[i][0], xs[i] + 28, 426, 320, 34, 27, C.ink, true);
    addText(slide, callouts[i][1], xs[i] + 28, 480, 315, 105, 21, C.muted, false);
  }
  addFooter(slide, 2);
  addNotes(
    slide,
    "Poser la tension : le produit ne crée pas une nouvelle base documentaire, il rend la base existante immédiatement exploitable.",
    [
      "AGENTS.md §1 — supported local file scope",
      "AGENTS.md §9 — privacy, security, and operational safeguards",
    ],
  );
}

// Slide 3 — timeline, adapted from Codex Grid slide 17.
{
  const slide = deck.slides.add();
  slide.background.fill = C.white;
  addTitle(slide, "Une recherche, du raccourci au fichier source.", 3);
  addText(
    slide,
    "Même geste pour une requête clavier ou vocale. Même service pour classer et ouvrir.",
    42,
    128,
    1040,
    48,
    24,
    C.muted,
    false,
  );
  addRule(slide, 42, 309, 1110, C.ink, 2, "demo-flow-line");
  addStage(slide, 42, "01", "DÉCLENCHER", "⌃⌥K", "Le panneau Spotlight apparaît sur l’écran actif.", true);
  addStage(slide, 452, "02", "CHERCHER", "Écrire ou parler", "Résultats top-10, annulation des requêtes obsolètes.");
  addStage(slide, 862, "03", "AGIR", "Ouvrir la source", "Seul le source_id traverse l’API.\nLe chemin est revalidé côté serveur.");
  addFooter(slide, 3);
  addNotes(
    slide,
    "Démontrer les trois gestes en moins d’une minute. Insister sur le fait qu’aucun chemin arbitraire n’est envoyé par le client.",
    [
      "README.md — native macOS app and shortcut behavior",
      "AGENTS.md §8.3 — Spotlight overlay, voice input, source_id opening",
    ],
  );
}

// Slide 4 — one architecture diagram.
{
  const slide = deck.slides.add();
  slide.background.fill = C.white;
  addTitle(slide, "La pile technique rend la démo simple.", 4);
  addText(
    slide,
    "Un pipeline local, versionné et reconstruisible. Les fichiers originaux restent la seule source de vérité.",
    42,
    124,
    1140,
    52,
    24,
    C.muted,
    false,
  );

  const nodeY = 258;
  const nodeW = 196;
  const nodeH = 218;
  const nodeXs = [42, 284, 526, 768, 1010];
  const nodeData = [
    ["01", "Dossiers\napprouvés", "Consentement\n+ FSEvents"],
    ["02", "Extraire\n+ chunker", "PDF · TXT\nMD · PPTX"],
    ["03", "Indexer\nlocalement", "SQLite · ES\nOllama local"],
    ["04", "Fusionner\nles rangs", "BM25 + kNN\n→ RRF"],
    ["05", "Servir\nle résultat", "SwiftUI\nREST · MCP"],
  ];

  const nodes = [];
  for (let i = 0; i < nodeData.length; i += 1) {
    const node = addRect(
      slide,
      nodeXs[i],
      nodeY,
      nodeW,
      nodeH,
      i === 2 ? C.accentPale : C.panel,
      i === 2 ? C.accent : "none",
      i === 2 ? 2 : 0,
      `architecture-node-${i + 1}`,
      true,
    );
    nodes.push(node);
  }
  for (let i = 0; i < nodes.length - 1; i += 1) {
    slide.shapes.connect(nodes[i], nodes[i + 1], {
      kind: "straight",
      fromSide: "right",
      toSide: "left",
      line: { style: "solid", fill: C.ink, width: 2 },
      tail: { type: "arrow", width: "sm", length: "sm" },
    });
  }
  for (let i = 0; i < nodeData.length; i += 1) {
    addText(slide, nodeData[i][0], nodeXs[i] + 18, nodeY + 16, 50, 24, 16, i === 2 ? C.accent : C.muted, true);
    addText(slide, nodeData[i][1], nodeXs[i] + 18, nodeY + 54, 160, 62, 24, C.ink, true);
    addText(slide, nodeData[i][2], nodeXs[i] + 18, nodeY + 142, 162, 54, 21, C.muted, false);
  }
  addText(
    slide,
    "BOUCLE DE CONFIANCE",
    42,
    524,
    240,
    26,
    16,
    C.accent,
    true,
  );
  addText(
    slide,
    "loopback uniquement  ·  secrets dans Keychain  ·  index dérivés et reconstruisibles",
    300,
    518,
    900,
    42,
    21,
    C.ink,
    false,
  );
  addFooter(slide, 4);
  addNotes(
    slide,
    "Présenter l’architecture de gauche à droite. Le point clé : REST, MCP et l’interface native partagent le même service applicatif de recherche.",
    [
      "AGENTS.md §3 — architecture and dependency direction",
      "AGENTS.md §3.2 — runtime components",
      "AGENTS.md §7.3 — hybrid ranking",
    ],
  );
}

// Slide 5 — hybrid retrieval comparison with merge.
{
  const slide = deck.slides.add();
  slide.background.fill = C.white;
  addTitle(slide, "BM25 + kNN : le mot exact et l’idée juste.", 5);
  addText(
    slide,
    "Deux branches, les mêmes filtres, une seule liste stable orientée source.",
    42,
    126,
    1000,
    44,
    24,
    C.muted,
    false,
  );

  const bm25 = addRect(slide, 42, 244, 360, 140, C.panel, "none", 0, "bm25-node", true);
  const knn = addRect(slide, 42, 416, 360, 140, C.accentPale, C.accent, 2, "knn-node", true);
  const rrf = addRect(slide, 554, 330, 270, 154, C.dark, "none", 0, "rrf-node", true);
  const sources = addRect(slide, 938, 330, 300, 154, C.panel, "none", 0, "source-node", true);
  slide.shapes.connect(bm25, rrf, {
    kind: "elbow",
    fromSide: "right",
    toSide: "left",
    line: { style: "solid", fill: C.ink, width: 2 },
    tail: { type: "arrow", width: "sm", length: "sm" },
  });
  slide.shapes.connect(knn, rrf, {
    kind: "elbow",
    fromSide: "right",
    toSide: "left",
    line: { style: "solid", fill: C.accent, width: 3 },
    tail: { type: "arrow", width: "sm", length: "sm" },
  });
  slide.shapes.connect(rrf, sources, {
    kind: "straight",
    fromSide: "right",
    toSide: "left",
    line: { style: "solid", fill: C.ink, width: 2 },
    tail: { type: "arrow", width: "sm", length: "sm" },
  });

  addText(slide, "LEXICAL", 68, 264, 120, 22, 15, C.muted, true);
  addText(slide, "BM25", 68, 302, 135, 42, 34, C.ink, true);
  addText(slide, "Mot exact\nnom propre\njargon métier", 220, 286, 160, 78, 21, C.muted, false);

  addText(slide, "SÉMANTIQUE", 68, 436, 140, 22, 15, C.accent, true);
  addText(slide, "kNN", 68, 474, 135, 42, 34, C.ink, true);
  addText(slide, "Idée proche\nmultilingue\nreformulation", 220, 458, 160, 78, 21, C.muted, false);

  addText(slide, "FUSION", 580, 350, 100, 22, 15, C.accent, true);
  addText(slide, "RRF", 580, 382, 100, 46, 38, C.white, true);
  addText(slide, "rangs réciproques", 580, 436, 200, 28, 21, "#CBD2E0", false);

  addText(slide, "RÉSULTATS", 964, 350, 110, 22, 15, C.muted, true);
  addText(slide, "Sources", 964, 382, 170, 46, 34, C.ink, true);
  addText(slide, "meilleur chunk\n+ références d’appui", 964, 430, 220, 52, 21, C.muted, false);

  addText(
    slide,
    "Résultat : un fichier pertinent ne gagne ni par répétition de mots, ni par similarité vague.",
    42,
    590,
    1100,
    50,
    24,
    C.ink,
    true,
  );
  addFooter(slide, 5);
  addNotes(
    slide,
    "Expliquer le compromis évité : la précision lexicale et la compréhension sémantique ne sont pas mises en concurrence, elles sont fusionnées.",
    [
      "AGENTS.md §7.3 — BM25 + approximate kNN + Reciprocal Rank Fusion",
      "backend/src/local_knowledge/application/ranking.py",
      "backend/src/local_knowledge/application/search/service.py",
    ],
  );
}

// Slide 6 — flat checklist, adapted from Codex Grid slide 15.
{
  const slide = deck.slides.add();
  slide.background.fill = C.white;
  addTitle(slide, "La confidentialité est une frontière système.", 6);
  addText(
    slide,
    "Zéro donnée\nhors de la\nmachine.",
    42,
    225,
    410,
    224,
    58,
    C.ink,
    true,
  );
  addText(
    slide,
    "Pas de télémétrie. Pas de repli cloud. Pas de chemin arbitraire à ouvrir.",
    42,
    490,
    390,
    78,
    22,
    C.muted,
    false,
  );
  addRow(slide, 510, 226, 690, "CONSENTEMENT", "Aucun dossier n’est lu avant approbation explicite.", true);
  addRow(slide, 510, 326, 690, "LOOPBACK", "REST, Elasticsearch et Ollama restent sur 127.0.0.1.");
  addRow(slide, 510, 426, 690, "SECRETS", "Jetons et identifiants vivent dans Keychain, jamais dans les fichiers.");
  addRow(slide, 510, 526, 690, "OUVERTURE", "Le serveur résout un source_id, revalide le chemin et bloque les échappements.");
  addFooter(slide, 6);
  addNotes(
    slide,
    "Faire de la confidentialité une propriété observable de l’architecture, pas une formulation marketing.",
    [
      "AGENTS.md §5.1 — consent and defaults",
      "AGENTS.md §8.1–8.2 — authenticated loopback REST/MCP and safe open_source",
      "AGENTS.md §9 — privacy and security release blockers",
    ],
  );
}

// Slide 7 — metric-led, adapted from Codex Grid slide 19.
{
  const slide = deck.slides.add();
  slide.background.fill = C.white;
  addTitle(slide, "Ce n’est plus une maquette : le cœur est livré.", 7);
  addText(
    slide,
    "Backend, indexation, retrieval, API, MCP et client macOS ont du code de production et des tests cités dans le ledger.",
    42,
    126,
    1130,
    60,
    24,
    C.muted,
    false,
  );
  const xs = [42, 452, 862];
  const metrics = [
    ["17", "capacités", "marquées « Implemented » dans le ledger"],
    ["4", "formats", "PDF · TXT · Markdown · PowerPoint"],
    ["768D", "embeddings", "embeddinggemma local et normalisé"],
  ];
  for (let i = 0; i < metrics.length; i += 1) {
    addRect(slide, xs[i], 292, 376, 318, i === 1 ? C.accentPale : C.panel, i === 1 ? C.accent : "none", i === 1 ? 2 : 0, `metric-${i + 1}`, true);
    addText(slide, metrics[i][0], xs[i] + 28, 330, 310, 100, 70, C.ink, true);
    addText(slide, metrics[i][1], xs[i] + 28, 447, 300, 42, 29, i === 1 ? C.accent : C.ink, true);
    addText(slide, metrics[i][2], xs[i] + 28, 516, 310, 60, 21, C.muted, false);
  }
  addFooter(slide, 7);
  addNotes(
    slide,
    "Le chiffre 17 vient du comptage des lignes Implemented du ledger, de la gouvernance jusqu’à la saisie vocale. Ne pas le présenter comme un KPI d’usage.",
    [
      "AGENTS.md §11 — feature ledger, 17 Implemented capability rows",
      "AGENTS.md §1 — four supported file formats",
      "AGENTS.md §3.2 and §7.1 — embeddinggemma, 768 dimensions",
    ],
  );
}

// Slide 8 — two-column comparison, adapted from Codex Grid slide 11.
{
  const slide = deck.slides.add();
  slide.background.fill = C.white;
  addTitle(slide, "Un seul moteur, deux expériences.", 8);
  addText(
    slide,
    "L’interface humaine et l’interface agentique partagent les mêmes règles de recherche, de classement et d’ouverture.",
    42,
    126,
    1130,
    64,
    24,
    C.muted,
    false,
  );
  addRect(slide, 42, 262, 560, 308, C.panel, "none", 0, "human-surface", true);
  addRect(slide, 678, 262, 560, 308, C.accentPale, C.accent, 2, "agent-surface", true);
  addText(slide, "POUR LES HUMAINS", 72, 292, 250, 26, 16, C.muted, true);
  addText(slide, "SwiftUI natif", 72, 340, 450, 48, 38, C.ink, true);
  addText(slide, "Raccourci global\nrecherche au clavier ou à la voix\nmenu-bar de statut\nouverture en un geste", 72, 410, 440, 126, 22, C.muted, false);

  addText(slide, "POUR LES AGENTS", 708, 292, 250, 26, 16, C.accent, true);
  addText(slide, "MCP local", 708, 340, 450, 48, 38, C.ink, true);
  addText(slide, "search_local_knowledge\nget_source_context\nlist_recent_sources\nopen_source explicite", 708, 410, 450, 126, 22, C.muted, false);

  addRect(slide, 548, 210, 184, 44, C.dark, "none", 0, "shared-service", true);
  addText(slide, "MÊME SERVICE", 560, 220, 160, 24, 17, C.white, true, {
    alignment: "center",
    verticalAlignment: "middle",
  });
  addFooter(slide, 8);
  addNotes(
    slide,
    "C’est un multiplicateur : chaque amélioration du service de recherche bénéficie immédiatement au client macOS, à REST et à MCP.",
    [
      "AGENTS.md §3.1 — shared application interfaces",
      "AGENTS.md §8.2 — exact initial MCP tool set",
      "AGENTS.md §8.3 — native macOS client",
    ],
  );
}

// Slide 9 — three-column differentiation, adapted from Codex Grid slide 07.
{
  const slide = deck.slides.add();
  slide.background.fill = C.white;
  addTitle(slide, "Pourquoi ce prototype peut gagner.", 9);
  addText(
    slide,
    "Il combine une utilité immédiate, une vraie discipline sécurité et une voie claire vers l’usage agentique.",
    42,
    128,
    1100,
    54,
    24,
    C.muted,
    false,
  );
  const xs = [42, 452, 862];
  const items = [
    ["01", "Local de bout en bout", "Même les embeddings, la voix et les requêtes restent sur l’appareil."],
    ["02", "Une seule vérité de ranking", "REST, MCP et UI retournent le même ordre stable, traçable jusqu’au chunk."],
    ["03", "Natif et agentique", "Le raccourci macOS sert l’humain.\nMCP donne le même contexte aux agents."],
  ];
  for (let i = 0; i < items.length; i += 1) {
    addRule(slide, xs[i], 270, 330, i === 1 ? C.accent : C.ink, i === 1 ? 4 : 2, `difference-rule-${i + 1}`);
    addText(slide, items[i][0], xs[i], 296, 80, 28, 16, i === 1 ? C.accent : C.muted, true);
    addText(slide, items[i][1], xs[i], 352, 340, 82, 32, C.ink, true);
    addText(slide, items[i][2], xs[i], 468, 340, 104, 21, C.muted, false);
  }
  addFooter(slide, 9);
  addNotes(
    slide,
    "Synthétiser la différenciation sans répéter la liste des fonctions : confidentialité structurelle, cohérence produit, double canal humain-agent.",
    [
      "AGENTS.md §7.3 — stable shared ranking",
      "AGENTS.md §8 — REST/MCP/macOS interfaces",
      "AGENTS.md §9 — on-device privacy constraints",
    ],
  );
}

// Slide 10 — roadmap timeline, adapted from Codex Grid slide 17.
{
  const slide = deck.slides.add();
  slide.background.fill = C.white;
  addTitle(slide, "Après le hackathon : industrialiser la promesse.", 10, {
    size: 48,
  });
  addText(
    slide,
    "Le ledger distingue clairement ce qui est prêt, ce qui doit être packagé et ce qui reste une extension.",
    42,
    130,
    1100,
    50,
    24,
    C.muted,
    false,
  );
  addRule(slide, 42, 309, 1110, C.ink, 2, "roadmap-line");
  addStage(slide, 42, "01", "AUJOURD’HUI", "Démo end-to-end", "Indexation, recherche hybride, REST, MCP, overlay macOS et voix locale.", true);
  addStage(slide, 452, "02", "PROCHAINE ÉTAPE", "Packaging production", "launchd, signature, notarisation, installation et cycle de mise à jour.");
  addStage(slide, 862, "03", "EXTENSIONS", "Plus de connaissance", "OCR, pages web, extension navigateur et nouveaux connecteurs explicites.");
  addFooter(slide, 10);
  addNotes(
    slide,
    "Présenter la feuille de route comme un ordre d’industrialisation, pas comme des capacités déjà livrées.",
    [
      "AGENTS.md §11 — Deferred: launchd packaging, signing/notarization, OCR, web ingestion, browser extension/UI",
    ],
  );
}

// Slide 11 — stacked closing, adapted from Codex Grid slide 26.
{
  const slide = deck.slides.add();
  slide.background.fill = C.white;
  addText(slide, "LOCAL KNOWLEDGE SEARCH", 42, 44, 360, 28, 17, C.accent, true);
  addText(
    slide,
    "Le Mac devient une\nmémoire privée,\ninstantanée et\nactionnable.",
    42,
    150,
    1060,
    360,
    68,
    C.ink,
    true,
    { name: "closing-message" },
  );
  addRule(slide, 42, 548, 190, C.accent, 5, "closing-accent");
  addText(
    slide,
    "Prochaine étape : packaging production + pilote utilisateur.",
    42,
    586,
    900,
    54,
    26,
    C.muted,
    false,
  );
  addText(slide, "HACKATHON · 2026", 1030, 614, 208, 28, 15, C.lightMuted, true, {
    alignment: "right",
  });
  addNotes(
    slide,
    "Revenir à la promesse d’ouverture. La demande est concrète : transformer la démo en build distribuable et l’éprouver avec un petit pilote.",
    [
      "README.md — current build flow",
      "AGENTS.md §11 — deferred production packaging work",
    ],
  );
}

await fs.mkdir(RENDER, { recursive: true });
for (const [index, slide] of deck.slides.items.entries()) {
  const stem = `slide-${String(index + 1).padStart(2, "0")}`;
  const png = await deck.export({ slide, format: "png", scale: 1 });
  await writeBlob(`${RENDER}/${stem}.png`, png);
  const layout = await slide.export({ format: "layout" });
  await fs.writeFile(`${RENDER}/${stem}.layout.json`, await layout.text());
}

const montage = await deck.export({ format: "webp", montage: true, scale: 1 });
await writeBlob(`${BUILD}/deck-montage.webp`, montage);

const pptx = await PresentationFile.exportPptx(deck);
await pptx.save(OUT);

console.log(`Saved ${OUT}`);
