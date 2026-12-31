/**
 * A form generated from a JSON Schema object (node parameters, governance check parameters).
 * Simple fields get a native control (select for enums, checkbox, number, text, comma-separated
 * lists); anything richer (nested objects, `oneOf`, `$ref`) gets a JSON text field. Empty fields
 * are left out so the default applies. The server validates the result; the form only guides.
 *
 * With `bindings`, each field can also take a workflow parameter (`{$param: name}`) or an
 * expression computed from upstream results (`{$expr: "..."}`), which the server parses.
 * With `nested`, an object with declared properties is a fieldset of its own fields instead
 * of a JSON field; `suggest` offers names (columns, dims) for string and list fields.
 *
 * v0.18: the schema goes through `sanitizeSchema` (`schema-sanitize.ts`) before any field is
 * built from it, and no `pattern` is ever compiled here.
 */
import { useEffect, useId, useRef, useState } from "react";

import { Checkbox, SegmentedControl } from "@/components/ui/overlays";
import { Field, Input, NativeSelect, Textarea } from "@/components/ui/primitives";

import { safeSchema } from "./schema-sanitize";

export type Json = string | number | boolean | null | Json[] | { [key: string]: Json };
export type JsonObject = { [key: string]: Json };
export type SchemaNode = { [key: string]: Json };

export interface BindingOptions {
  /** Workflow parameters a field may take (`{$param: name}`). */
  params: string[];
  /** Allow `{$expr: "..."}` values. */
  expressions: boolean;
}

type Kind = "enum" | "boolean" | "integer" | "number" | "string" | "list" | "object" | "json";
type ItemType = "string" | "number" | "integer";

interface TupleModel {
  /** One type per declared position. */
  types: ItemType[];
  /** The type of values after the declared positions (`items`); text when the schema has no rule. */
  rest: ItemType;
  min: number | null;
  max: number | null;
}

function itemTypeOf(node: Json | undefined): ItemType | null {
  const t = obj(node)?.type;
  return t === "string" || t === "number" || t === "integer" ? t : null;
}

/** The positions of a `prefixItems` array, when every position is text or a number. */
function tupleOf(s: SchemaNode): TupleModel | null {
  if (!Array.isArray(s.prefixItems) || !s.prefixItems.length) return null;
  const types = s.prefixItems.map(itemTypeOf);
  if (types.some((t) => t === null)) return null;
  const count = (v: Json | undefined) => (typeof v === "number" && Number.isInteger(v) && v >= 0 ? v : null);
  return { types: types as ItemType[], rest: itemTypeOf(s.items) ?? "string", min: count(s.minItems), max: count(s.maxItems) };
}

const NOUN: Record<ItemType, [string, string]> = { integer: ["whole number", "whole numbers"], number: ["number", "numbers"], string: ["value", "values"] };

/** "3 whole numbers", "2 to 4 numbers", "at least 2 values": what a fixed-length field takes. */
function tupleNeeds(t: TupleModel): string {
  const same = t.types.every((x) => x === t.types[0]) && (t.max !== null && t.max <= t.types.length ? true : t.rest === t.types[0]);
  const [one, many] = NOUN[same ? t.types[0]! : "string"];
  if (t.min !== null && t.min === t.max) return `${t.min} ${t.min === 1 ? one : many}`;
  if (t.min !== null && t.max !== null) return `${t.min} to ${t.max} ${many}`;
  if (t.min !== null) return `at least ${t.min} ${t.min === 1 ? one : many}`;
  if (t.max !== null) return `at most ${t.max} ${t.max === 1 ? one : many}`;
  return many;
}

interface FieldModel {
  key: string;
  label: string;
  description: string | null;
  kind: Kind;
  itemType: "string" | "number" | "integer" | null;
  /** A fixed-length array (`prefixItems`, a tuple): the type of each position and the count. */
  tuple: TupleModel | null;
  options: Json[];
  required: boolean;
  default: Json | undefined;
  minimum: number | null;
  maximum: number | null;
  schema: SchemaNode;
}

function obj(v: Json | undefined): SchemaNode | null {
  return v && typeof v === "object" && !Array.isArray(v) ? v : null;
}

/** Drop `null` from `anyOf: [T, null]`; keep richer unions as they are. */
function effective(schema: SchemaNode): SchemaNode {
  const any = Array.isArray(schema.anyOf) ? (schema.anyOf.map(obj).filter(Boolean) as SchemaNode[]) : null;
  if (any) {
    const nonNull = any.filter((s) => s.type !== "null");
    if (nonNull.length === 1) return { ...nonNull[0]!, ...(schema.description !== undefined ? { description: schema.description } : {}), ...(schema.default !== undefined ? { default: schema.default } : {}) };
  }
  return schema;
}

function humanize(key: string): string {
  const s = key.replace(/_/g, " ");
  return s.charAt(0).toUpperCase() + s.slice(1);
}

export function fieldsOf(schema: SchemaNode, nested = false): FieldModel[] {
  const props = obj(schema.properties) ?? {};
  const required = new Set(Array.isArray(schema.required) ? schema.required.filter((x): x is string => typeof x === "string") : []);
  return Object.entries(props).map(([key, raw]) => {
    const s = effective(obj(raw) ?? {});
    const type = typeof s.type === "string" ? s.type : null;
    let kind: Kind = "json";
    let itemType: FieldModel["itemType"] = null;
    let tuple: TupleModel | null = null;
    if (Array.isArray(s.enum) && s.enum.every((e) => typeof e !== "object" || e === null)) kind = "enum";
    else if (type === "boolean") kind = "boolean";
    else if (type === "integer") kind = "integer";
    else if (type === "number") kind = "number";
    else if (type === "string") kind = "string";
    else if (nested && (type === "object" || type === null) && obj(s.properties) && Object.keys(obj(s.properties)!).length) kind = "object";
    else if (type === "array" && tupleOf(s)) {
      // A tuple: each position keeps its declared type (it used to fall to a list of text).
      kind = "list";
      tuple = tupleOf(s);
    } else if (type === "array" && !Array.isArray(s.prefixItems)) {
      const it = obj(s.items);
      const t = it && typeof it.type === "string" ? it.type : null;
      if (t === "string" || t === "number" || t === "integer") {
        kind = "list";
        itemType = t;
      } else if (!it) {
        kind = "list";
        itemType = "string";
      }
    }
    const num = (v: Json | undefined) => (typeof v === "number" ? v : null);
    return {
      key,
      label: typeof s.title === "string" && s.title.toLowerCase() !== key.replace(/_/g, " ") ? s.title : humanize(key),
      description: typeof s.description === "string" ? s.description : null,
      kind,
      itemType,
      tuple,
      options: Array.isArray(s.enum) ? s.enum : [],
      required: required.has(key),
      default: s.default,
      minimum: num(s.minimum) ?? num(s.exclusiveMinimum),
      maximum: num(s.maximum) ?? num(s.exclusiveMaximum),
      schema: s,
    };
  });
}

export function isParamRef(v: Json | undefined): v is { $param: string } {
  return Boolean(v && typeof v === "object" && !Array.isArray(v) && Object.keys(v).length === 1 && typeof v.$param === "string");
}

export function isExpr(v: Json | undefined): v is { $expr: string } {
  return Boolean(v && typeof v === "object" && !Array.isArray(v) && Object.keys(v).length === 1 && typeof v.$expr === "string");
}

function display(v: Json | undefined): string {
  if (v === undefined || v === null) return "";
  return typeof v === "string" ? v : JSON.stringify(v);
}

function parseList(text: string, itemType: FieldModel["itemType"], tuple: TupleModel | null = null): { ok: true; value: Json[] } | { ok: false; error: string } {
  const parts = text
    .split(",")
    .map((s) => s.trim())
    .filter(Boolean);
  if (tuple) {
    // Each position has its own type, and the count is part of the rule.
    const error = `Type ${tupleNeeds(tuple)} with a comma between each ${tuple.types.every((t) => t !== "string") ? "number" : "value"}.`;
    if ((tuple.min !== null && parts.length < tuple.min) || (tuple.max !== null && parts.length > tuple.max)) return { ok: false, error };
    const value: Json[] = [];
    for (const [i, part] of parts.entries()) {
      const t = tuple.types[i] ?? tuple.rest;
      if (t === "string") {
        value.push(part);
        continue;
      }
      const n = Number(part);
      if (!Number.isFinite(n) || (t === "integer" && !Number.isInteger(n))) return { ok: false, error };
      value.push(n);
    }
    return { ok: true, value };
  }
  if (itemType === "string" || itemType === null) return { ok: true, value: parts };
  const nums = parts.map(Number);
  if (nums.some((n) => !Number.isFinite(n))) return { ok: false, error: "Type numbers with a comma between each number." };
  if (itemType === "integer" && nums.some((n) => !Number.isInteger(n))) return { ok: false, error: "Type whole numbers with a comma between each number." };
  return { ok: true, value: nums };
}

type Source = "value" | "param" | "expr";

function SourcePicker({ value, onChange, bindings, label }: { value: Source; onChange: (s: Source) => void; bindings: BindingOptions; label: string }) {
  const options: { value: Source; label: string; title: string }[] = [{ value: "value", label: "Value", title: "A fixed value" }];
  if (bindings.params.length) options.push({ value: "param", label: "Parameter", title: "A workflow parameter that you set for each run" });
  if (bindings.expressions) options.push({ value: "expr", label: "Expression", title: "A value that the app calculates from upstream results" });
  if (options.length < 2) return null;
  return <SegmentedControl label={`Where ${label} comes from`} value={value} onValueChange={onChange} options={options} className="h-7" />;
}

function Suggestions({ names, onPick, label }: { names: string[]; onPick: (name: string) => void; label: string }) {
  if (!names.length) return null;
  return (
    <div className="flex flex-wrap items-center gap-1" role="group" aria-label={`Add to ${label}`}>
      <span className="text-xs text-muted-foreground">Add:</span>
      {names.slice(0, 24).map((n) => (
        <button key={n} type="button" onClick={() => onPick(n)} className="rounded border bg-muted/50 px-1.5 py-0.5 font-mono text-xs hover:bg-accent">
          {n}
        </button>
      ))}
    </div>
  );
}

function SchemaField({
  field,
  value,
  onChange,
  error,
  bindings,
  idPrefix,
  disabled,
  suggest,
  nested,
}: {
  field: FieldModel;
  value: Json | undefined;
  onChange: (v: Json | undefined) => void;
  error?: string | undefined;
  bindings?: BindingOptions | undefined;
  idPrefix: string;
  disabled?: boolean | undefined;
  suggest?: string[] | undefined;
  nested?: boolean | undefined;
}) {
  const id = `${idPrefix}-${field.key}`;
  const source: Source = isParamRef(value) ? "param" : isExpr(value) ? "expr" : "value";
  const [text, setText] = useState(() => (field.kind === "list" && Array.isArray(value) ? value.map(String).join(", ") : field.kind === "json" && source === "value" && value !== undefined ? JSON.stringify(value) : ""));
  const [localError, setLocalError] = useState<string | null>(null);
  /** What this field last emitted: its own edits must not reformat the text being typed. */
  const emitted = useRef<string | undefined>(JSON.stringify(value));
  const emit = (v: Json | undefined) => {
    emitted.current = JSON.stringify(v);
    onChange(v);
  };
  // Follow outside changes (YAML edits, another node selected).
  useEffect(() => {
    if (JSON.stringify(value) === emitted.current) return;
    emitted.current = JSON.stringify(value);
    if (field.kind === "list") setText(Array.isArray(value) ? value.map(String).join(", ") : "");
    if (field.kind === "json" && !isParamRef(value) && !isExpr(value)) setText(value === undefined ? "" : JSON.stringify(value));
    setLocalError(null);
  }, [value, field.kind]);

  const hintParts = [field.description, field.tuple ? `Needs ${tupleNeeds(field.tuple)}` : null, field.default !== undefined ? `Default: ${display(field.default)}` : null, field.minimum !== null || field.maximum !== null ? `Range: ${field.minimum ?? "…"} to ${field.maximum ?? "…"}` : null].filter(Boolean);
  const hint = hintParts.join(" · ") || undefined;
  const label = `${field.label}${field.required ? " (necessary)" : ""}`;

  let control: React.ReactNode;
  if (source === "param" && bindings) {
    control = (
      <NativeSelect id={id} value={isParamRef(value) ? value.$param : ""} disabled={disabled} onChange={(e) => onChange(e.target.value ? { $param: e.target.value } : undefined)}>
        <option value="">Select a parameter</option>
        {bindings.params.map((p) => (
          <option key={p} value={p}>
            params.{p}
          </option>
        ))}
      </NativeSelect>
    );
  } else if (source === "expr") {
    control = (
      <Input
        id={id}
        className="font-mono text-xs"
        spellCheck={false}
        placeholder="if(nodes.wanders.value, 1, 0)"
        value={isExpr(value) ? value.$expr : ""}
        disabled={disabled}
        onChange={(e) => onChange({ $expr: e.target.value })}
      />
    );
  } else if (field.kind === "enum") {
    control = (
      <NativeSelect id={id} value={value === undefined ? "" : JSON.stringify(value)} disabled={disabled} onChange={(e) => onChange(e.target.value ? (JSON.parse(e.target.value) as Json) : undefined)}>
        <option value="">{field.default !== undefined ? `Default (${display(field.default)})` : "Not set"}</option>
        {field.options.map((o) => (
          <option key={JSON.stringify(o)} value={JSON.stringify(o)}>
            {display(o)}
          </option>
        ))}
      </NativeSelect>
    );
  } else if (field.kind === "boolean") {
    const checked = typeof value === "boolean" ? value : field.default === true;
    control = (
      <span className="flex items-center gap-2">
        <Checkbox id={id} checked={checked} disabled={disabled} onCheckedChange={(c) => onChange(c === true)} aria-describedby={hint ? `${id}-hint` : undefined} />
        <span className="text-xs text-muted-foreground">{value === undefined ? "Default" : checked ? "On" : "Off"}</span>
      </span>
    );
  } else if (field.kind === "integer" || field.kind === "number") {
    control = (
      <Input
        id={id}
        type="number"
        inputMode="decimal"
        step={field.kind === "integer" ? 1 : "any"}
        {...(field.minimum !== null ? { min: field.minimum } : {})}
        {...(field.maximum !== null ? { max: field.maximum } : {})}
        placeholder={field.default !== undefined ? display(field.default) : undefined}
        value={typeof value === "number" ? value : ""}
        disabled={disabled}
        onChange={(e) => {
          if (e.target.value === "") onChange(undefined);
          else {
            const n = Number(e.target.value);
            if (Number.isFinite(n)) onChange(field.kind === "integer" ? Math.trunc(n) : n);
          }
        }}
      />
    );
  } else if (field.kind === "object") {
    const current = obj(value ?? null) ?? {};
    // Collapsed until it holds a value (or a problem), so long settings stay scannable.
    return (
      <details className="rounded-md border" data-field={field.key} open={Object.keys(current).length > 0 || Boolean(error)}>
        <summary className="cursor-pointer px-3 py-2 text-sm font-medium">
          {label}
          {Object.keys(current).length ? <span className="ml-2 font-mono text-xs font-normal text-muted-foreground">{Object.keys(current).join(", ")}</span> : null}
        </summary>
        <div className="grid gap-3 px-3 pb-3">
          {hint ? <p className="text-xs text-muted-foreground">{hint}</p> : null}
          {error ? (
            <p role="alert" className="text-xs font-medium text-destructive">
              {error}
            </p>
          ) : null}
          <SchemaForm schema={field.schema} value={current} onChange={(next) => onChange(Object.keys(next).length ? next : undefined)} disabled={disabled} nested={nested} empty="" />
        </div>
      </details>
    );
  } else if (field.kind === "string") {
    control = (
      <>
        <Input
          id={id}
          list={suggest?.length ? `${id}-names` : undefined}
          placeholder={field.default !== undefined ? display(field.default) : undefined}
          value={typeof value === "string" ? value : ""}
          disabled={disabled}
          onChange={(e) => onChange(e.target.value === "" ? undefined : e.target.value)}
        />
        {suggest?.length ? (
          <datalist id={`${id}-names`}>
            {suggest.map((n) => (
              <option key={n} value={n} />
            ))}
          </datalist>
        ) : null}
      </>
    );
  } else if (field.kind === "list") {
    control = (
      <Input
        id={id}
        placeholder={Array.isArray(field.default) ? field.default.map(String).join(", ") : field.tuple ? field.tuple.types.map((t) => (t === "string" ? "a" : "0")).join(", ") : "a, b, c"}
        value={text}
        disabled={disabled}
        onChange={(e) => {
          setText(e.target.value);
          if (!e.target.value.trim()) {
            setLocalError(null);
            emit(undefined);
            return;
          }
          const parsed = parseList(e.target.value, field.itemType, field.tuple);
          if (parsed.ok) {
            setLocalError(null);
            emit(parsed.value);
          } else setLocalError(parsed.error);
        }}
      />
    );
  } else {
    control = (
      <Textarea
        id={id}
        className="min-h-16 font-mono text-xs"
        spellCheck={false}
        placeholder={field.default !== undefined ? JSON.stringify(field.default) : "{ }"}
        value={text}
        disabled={disabled}
        onChange={(e) => {
          setText(e.target.value);
          if (!e.target.value.trim()) {
            setLocalError(null);
            emit(undefined);
            return;
          }
          try {
            emit(JSON.parse(e.target.value) as Json);
            setLocalError(null);
          } catch {
            setLocalError("The JSON is not correct. Correct the JSON.");
          }
        }}
      />
    );
  }

  return (
    <div className="grid gap-1.5" data-field={field.key}>
      <Field label={label} htmlFor={id} hint={hint} error={localError ?? error}>
        {control}
      </Field>
      {field.kind === "list" && suggest && source === "value" && !disabled ? (
        <Suggestions
          label={field.label}
          names={suggest.filter((n) => !(Array.isArray(value) && value.includes(n)))}
          onPick={(n) => {
            const next = [...(Array.isArray(value) ? value : []), n];
            setText(next.map(String).join(", "));
            emit(next);
          }}
        />
      ) : null}
      {bindings ? (
        <SourcePicker
          label={field.label}
          bindings={bindings}
          value={source}
          onChange={(s) => {
            if (s === source) return;
            if (s === "param") onChange(bindings.params[0] ? { $param: bindings.params[0] } : undefined);
            else if (s === "expr") onChange({ $expr: "" });
            else onChange(undefined);
          }}
        />
      ) : null}
    </div>
  );
}

export function SchemaForm({
  schema,
  value,
  onChange,
  errors = {},
  bindings,
  skip = [],
  disabled,
  empty = "This item has no settings.",
  suggest = {},
  nested = false,
}: {
  schema: SchemaNode;
  value: JsonObject;
  onChange: (next: JsonObject) => void;
  /** Field key → problem (e.g. from a validation pointer `/with/<key>`). */
  errors?: Record<string, string>;
  bindings?: BindingOptions;
  /** Keys rendered elsewhere (a branch's condition editor). */
  skip?: string[];
  disabled?: boolean | undefined;
  empty?: string;
  /** Field key → names to offer (a datalist for text, "Add" chips for lists). */
  suggest?: Record<string, string[]>;
  /** Render objects with declared properties as nested fieldsets. */
  nested?: boolean | undefined;
}) {
  const idPrefix = useId().replace(/:/g, "");
  // v0.18 D11: the form renders only from the keyword allow-list (defence in depth; the
  // server already stripped or refused anything unsafe).
  const fields = fieldsOf(safeSchema(schema), nested).filter((f) => !skip.includes(f.key));
  const unknown = Object.keys(value).filter((k) => !fields.some((f) => f.key === k) && !skip.includes(k));
  if (!fields.length && !unknown.length) return empty ? <p className="text-sm text-muted-foreground">{empty}</p> : null;
  const set = (key: string, v: Json | undefined) => {
    const next = { ...value };
    if (v === undefined) delete next[key];
    else next[key] = v;
    onChange(next);
  };
  return (
    <div className="grid gap-4">
      {fields.map((f) => (
        <SchemaField
          key={f.key}
          field={f}
          value={value[f.key]}
          onChange={(v) => set(f.key, v)}
          error={errors[f.key]}
          bindings={bindings}
          idPrefix={idPrefix}
          disabled={disabled}
          suggest={suggest[f.key]}
          nested={nested}
        />
      ))}
      {unknown.length ? (
        <p role="alert" className="text-xs text-warning">
          This item does not have {unknown.length === 1 ? "this setting" : "these settings"}: {unknown.join(", ")}. Remove {unknown.length === 1 ? "it" : "them"} in the YAML view.
        </p>
      ) : null}
    </div>
  );
}
