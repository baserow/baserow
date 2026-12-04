import { getClient } from "../client";
import { createDatabase } from "./database/database";
import { createTable } from "./database/table";
import type { Workspace } from "./workspace";

export async function enableKuma(workspace: Workspace) {
  const user = workspace.user;
  const client = getClient(user);
  const scope = `?workspace_id=${workspace.id}`;
  const { data: provider } = await client.post(`ai-providers/${scope}`, {
    provider_type: "openai",
    api_key: "e2e-unused",
    extra_settings: { base_url: "https://unused.example.invalid/v1" },
    models: [
      { model_identifier: "gpt-4o-mini", feature_types: ["kuma", "ai_fields"] },
    ],
  });
  await client.put(`ai-providers/features/kuma/${scope}`, {
    mode: "model",
    model_id: provider.models[0].id,
  });
}

export async function createProjectsTable(workspace: Workspace) {
  await enableKuma(workspace);
  const user = workspace.user;
  const database = await createDatabase(user, "Projects", workspace);
  return createTable(user, "Projects", database, [["Name"], ["Website"]]);
}
