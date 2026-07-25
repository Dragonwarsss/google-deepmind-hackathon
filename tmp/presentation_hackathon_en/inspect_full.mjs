import fs from "node:fs/promises";
import { FileBlob, PresentationFile } from "@oai/artifact-tool";

const source =
  "/Users/mehdi/Documents/Google Deepmind/Local_Knowledge_Search_Hackathon.pptx";
const output =
  "/Users/mehdi/Documents/Google Deepmind/tmp/presentation_hackathon_en/template-inspect/template-inspect-full.ndjson";

const presentation = await PresentationFile.importPptx(
  await FileBlob.load(source),
);
const snapshot = await presentation.inspect({
  kind: "slide,textbox,shape,image,table,chart,notes,layout",
  include: "id,slide,name,title,text,textPreview,textChars,textLines,bbox,bboxUnit,isPlaceholder,alt",
  maxChars: 1000000,
});
await fs.writeFile(output, snapshot.ndjson);
console.log(output);
