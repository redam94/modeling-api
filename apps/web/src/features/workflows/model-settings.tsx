/**
 * The `settings` of a `model.fit` node (v0.23). The node's own schema says only "an object", so
 * the node editor showed a JSON box. Here the box becomes the chosen model's own form: the
 * settings schema of the model in the catalog (`GET /v1/catalog`, the same query and the same
 * `$ref` inlining as the spec builder's model block), drawn by the shared `SchemaForm`.
 *
 * The form only writes what the user changes:
 *
 * - A value from a workflow parameter (`{$param}`) or an expression (`{$expr}`) keeps its
 *   source control, as in each other node field.
 * - A key that the model does not list stays in the document; the form names it.
 * - A group (an object of the model, such as `adstock`) or a list that holds a parameter or an
 *   expression inside it shows as JSON. The fields of a group have no source control, so a
 *   bound value there would look empty; a list field holds text, so it would flatten the
 *   bound value and write that text back at the next key.
 *
 * The JSON box of before comes back, with the reason in plain words, when there is no schema
 * to draw: no model chosen, a model that is not in the catalog, a catalog that did not load, or
 * settings that are not a plain group of values (the whole block can come from one expression).
 *
 * Loaded on demand by the node editor: the catalog is read only when a `model.fit` node is open.
 */
import { useMemo } from "react";

import { useCatalog } from "@/api/queries";
import { findModel } from "@/features/editor/spec-hints";
import { fieldsOf, isExpr, isParamRef, SchemaForm, type BindingOptions, type Json, type JsonObject, type SchemaNode } from "@/features/forms/json-schema-form";
import { safeSchema } from "@/features/forms/schema-sanitize";
import { inlineRefs } from "@/features/spec-builder/schema-utils";

import { splitModelRef } from "./pickers";

function isBinding(v: Json | undefined): boolean {
  return isParamRef(v) || isExpr(v);
}

/** Does `v` hold a `{$param}` or an `{$expr}` at any depth? */
function holdsBinding(v: Json | undefined): boolean {
  if (v === null || typeof v !== "object") return false;
  if (isBinding(v)) return true;
  return (Array.isArray(v) ? v : Object.values(v)).some(holdsBinding);
}

function isPlainObject(v: Json | undefined): v is JsonObject {
  return v !== null && typeof v === "object" && !Array.isArray(v);
}

/**
 * `schema` with each group and each list that holds a bound value inside it turned into a free
 * value, which the form draws as JSON. A field that is itself bound keeps its schema: the form
 * shows its source.
 */
export function schemaForValue(schema: SchemaNode, value: JsonObject): SchemaNode {
  const props = schema.properties;
  if (!isPlainObject(props)) return schema;
  const next: JsonObject = { ...props };
  let changed = false;
  for (const field of fieldsOf(schema, true)) {
    const v = value[field.key];
    if ((field.kind !== "object" && field.kind !== "list") || isBinding(v) || !holdsBinding(v)) continue;
    // No `type`: a bare array would be a list of text again.
    next[field.key] = field.description ? { description: field.description } : {};
    changed = true;
  }
  return changed ? { ...schema, properties: next } : schema;
}

export interface ModelSettingsProps {
  /** The node's `model` (`ts.sarimax@^1`); empty when none is chosen or it is not a fixed text. */
  model: string;
  /** The node's `settings`, as the document has it. */
  value: Json | undefined;
  /** The node's own schema of `settings`: what the JSON box is drawn from. */
  fallback: SchemaNode;
  /** `undefined` removes `settings` from the node. */
  onChange: (next: Json | undefined) => void;
  /** Problems the server found below `/with/settings`: the pointer below it, and the message. */
  problems: { path: string[]; message: string }[];
  bindings: BindingOptions;
}

export default function ModelSettings({ model, value, fallback, onChange, problems, bindings }: ModelSettingsProps) {
  const catalog = useCatalog();
  const modelId = splitModelRef(model).id;
  const manifest = modelId && catalog.data ? findModel(catalog.data, model) : null;
  const schema = useMemo(() => (manifest?.settings_schema ? safeSchema(inlineRefs(manifest.settings_schema)) : null), [manifest]);
  const plain = value === undefined || (isPlainObject(value) && !isBinding(value));
  const settings = useMemo<JsonObject>(() => (isPlainObject(value) ? value : {}), [value]);
  const formSchema = useMemo(() => (schema ? schemaForValue(schema, settings) : null), [schema, settings]);

  /** Why the model's own form cannot show (then the JSON box does); `null` when it can. */
  let reason: string | null = null;
  if (isExpr(value)) reason = "The settings come from an expression. To use the form of the model, set the source to Value. This removes the expression.";
  else if (isParamRef(value)) reason = "The settings come from a parameter. To use the form of the model, set the source to Value. This removes the parameter.";
  else if (!plain) reason = "The settings are not a group of named values, so the form of the model cannot show them. Correct them as JSON.";
  else if (!modelId) reason = "Choose a model to see its settings as a form. Until then, type the settings as JSON.";
  else if (catalog.isPending) return <p className="text-sm text-muted-foreground">Loading the settings of the model…</p>;
  else if (catalog.isError) reason = "The app could not load the settings of this model. Type the settings as JSON.";
  else if (!manifest) reason = `${modelId} is not in the catalog. Type its settings as JSON.`;
  else if (!formSchema) reason = "This model does not describe its settings. Type the settings as JSON.";

  if (reason !== null || !formSchema) {
    return (
      <div className="grid gap-2" data-testid="model-settings-json">
        <SchemaForm
          schema={{ type: "object", properties: { settings: fallback } }}
          value={value === undefined ? {} : { settings: value }}
          onChange={(next) => onChange(next.settings)}
          errors={problems[0] ? { settings: problems[0].message } : {}}
          bindings={bindings}
          empty=""
        />
        <p className="text-xs text-muted-foreground">{reason}</p>
      </div>
    );
  }

  const errors: Record<string, string> = {};
  const general: string[] = [];
  for (const { path, message } of problems) {
    if (path[0]) errors[path[0]] ??= message;
    else general.push(message);
  }
  return (
    <fieldset className="grid gap-3 rounded-md border p-3" data-testid="model-settings">
      <legend className="px-1 text-sm font-medium">Settings of the model</legend>
      {general.map((message) => (
        <p key={message} role="alert" className="text-xs font-medium text-destructive">
          {message}
        </p>
      ))}
      <SchemaForm
        schema={formSchema}
        value={settings}
        onChange={(next) => onChange(Object.keys(next).length ? next : undefined)}
        errors={errors}
        bindings={bindings}
        nested
        empty="This model has no settings."
      />
    </fieldset>
  );
}
