import "./editor.css";
import { BLOCKS, DRAG_MIME } from "./constants";
import type { Block } from "./constants";

function onDragStart(event: React.DragEvent<HTMLDivElement>, block: Block) {
  event.dataTransfer.setData(DRAG_MIME, block.type);
  event.dataTransfer.effectAllowed = "move";
}

export default function Sidebar() {
  return (
    <aside className="sidebar">
      <h2 className="sidebar-title">Blocks</h2>
      <p className="sidebar-help">Drag a block onto the canvas.</p>

      {BLOCKS.map((block) => (
        <div
          key={block.type}
          className={block.disabled ? "block block--disabled" : "block"}
          draggable={!block.disabled}
          onDragStart={
            block.disabled ? undefined : (e) => onDragStart(e, block)
          }
          title={block.disabled ? "Not available yet" : "Drag onto the canvas"}
          aria-disabled={block.disabled ? true : undefined}
        >
          <span className="block-label">{block.label}</span>
          <span className="block-hint">{block.hint}</span>
        </div>
      ))}
    </aside>
  );
}
