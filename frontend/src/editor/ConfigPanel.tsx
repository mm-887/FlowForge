import { useState } from "react";
import type { ReactNode } from "react";
import { BLOCKS } from "./constants";
import { parseOperand, RETRY_LIMITS, withRetry } from "./config";
import type { NodeConfig, FlowNode } from "../workflow/types";

const METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE"];
const OPERATORS = [
  "equals",
  "not_equals",
  "greater_than",
  "less_than",
  "contains",
];
const REPEATS = ["once", "daily", "weekly"];

const str = (value: unknown): string =>
  typeof value === "string" ? value : "";

function Field({
  label,
  hint,
  children,
}: {
  label: string;
  hint?: string;
  children: ReactNode;
}) {
  return (
    <label className="field">
      <span className="field-label">{label}</span>
      {children}
      {hint && <span className="field-hint">{hint}</span>}
    </label>
  );
}

type Setter = (patch: NodeConfig) => void;
function TextField(props: {
  label: string;
  name: string;
  config: NodeConfig;
  set: Setter;
  hint?: string;
  type?: "text" | "time";
  multiline?: boolean;
}) {
  const { label, name, config, set, hint, type = "text", multiline } = props;
  return (
    <Field label={label} hint={hint}>
      {multiline ? (
        <textarea
          rows={4}
          value={str(config[name])}
          onChange={(e) => set({ [name]: e.target.value })}
        />
      ) : (
        <input
          type={type}
          value={str(config[name])}
          onChange={(e) => set({ [name]: e.target.value })}
        />
      )}
    </Field>
  );
}

function SelectField(props: {
  label: string;
  name: string;
  options: string[];
  config: NodeConfig;
  set: Setter;
}) {
  const { label, name, options, config, set } = props;
  return (
    <Field label={label}>
      <select
        value={str(config[name])}
        onChange={(e) => set({ [name]: e.target.value })}
      >
        {options.map((option) => (
          <option key={option} value={option}>
            {option}
          </option>
        ))}
      </select>
    </Field>
  );
}

function OperandField(props: {
  label: string;
  name: string;
  config: NodeConfig;
  set: Setter;
}) {
  const { label, name, config, set } = props;
  const [text, setText] = useState(String(config[name] ?? ""));
  return (
    <Field label={label} hint="A value, or a placeholder like {{n2.output.x}}">
      <input
        value={text}
        onChange={(e) => {
          setText(e.target.value);
          set({ [name]: parseOperand(e.target.value) });
        }}
      />
    </Field>
  );
}

function NumberField(props: {
  label: string;
  value: number;
  min: number;
  max?: number;
  step?: number;
  onCommit: (n: number) => void;
}) {
  const { label, value, min, max, step, onCommit } = props;
  const [text, setText] = useState(String(value));
  return (
    <Field label={label}>
      <input
        type="number"
        min={min}
        max={max}
        step={step}
        value={text}
        onChange={(e) => {
          setText(e.target.value);
          const n = Number(e.target.value);
          if (e.target.value.trim() !== "" && !Number.isNaN(n)) {
            onCommit(n);
          }
        }}
        onBlur={() => setText(String(value))}
      />
    </Field>
  );
}

type Props = {
  node: FlowNode | undefined;
  onChange: (id: string, patch: NodeConfig) => void;
};

export default function ConfigPanel({ node, onChange }: Props) {
  if (!node) {
    return (
      <aside className="config-panel">
        <p className="config-empty">Select a block to edit its settings.</p>
      </aside>
    );
  }

  const config = node.data.config;
  const set: Setter = (patch) => onChange(node.id, patch);
  const title = BLOCKS.find((b) => b.type === node.type)?.label ?? node.type;

  return (
    <aside className="config-panel">
      <h2 className="config-title">{title}</h2>
      <p className="config-id">
        Id <code>{node.id}</code>. Later blocks can read its result with{" "}
        <code>{`{{${node.id}.output...}}`}</code>.
      </p>

      {node.type === "schedule_trigger" && (
        <>
          <TextField
            label="Time (24 h)"
            name="time"
            type="time"
            config={config}
            set={set}
          />
          <TextField
            label="Timezone"
            name="timezone"
            config={config}
            set={set}
            hint="For example Asia/Kolkata"
          />
          <SelectField
            label="Repeat"
            name="repeat"
            options={REPEATS}
            config={config}
            set={set}
          />
        </>
      )}

      {node.type === "http_request" && <HttpFields config={config} set={set} />}

      {node.type === "condition" && (
        <>
          <OperandField label="Left" name="left" config={config} set={set} />
          <SelectField
            label="Operator"
            name="operator"
            options={OPERATORS}
            config={config}
            set={set}
          />
          <OperandField label="Right" name="right" config={config} set={set} />
        </>
      )}

      {node.type === "send_message" && (
        <>
          <TextField
            label="To"
            name="to"
            config={config}
            set={set}
            hint='"default" uses the default recipient'
          />
          <TextField
            label="Message"
            name="message"
            config={config}
            set={set}
            multiline
          />
        </>
      )}

      {node.type === "agent" && (
        <p className="config-empty">The Agent block is not available yet.</p>
      )}
    </aside>
  );
}

function HttpFields({ config, set }: { config: NodeConfig; set: Setter }) {
  const retry = withRetry(config.retry, {});
  return (
    <>
      <TextField
        label="URL"
        name="url"
        config={config}
        set={set}
        hint="Placeholders are allowed"
      />
      <SelectField
        label="Method"
        name="method"
        options={METHODS}
        config={config}
        set={set}
      />
      <NumberField
        label="Max attempts"
        value={retry.max_attempts}
        min={RETRY_LIMITS.minAttempts}
        max={RETRY_LIMITS.maxAttempts}
        onCommit={(n) =>
          set({ retry: withRetry(config.retry, { max_attempts: n }) })
        }
      />
      <NumberField
        label="Delay between attempts (seconds)"
        value={retry.delay_sec}
        min={0}
        step={0.5}
        onCommit={(n) =>
          set({ retry: withRetry(config.retry, { delay_sec: n }) })
        }
      />
    </>
  );
}
