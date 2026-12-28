import { getClient } from "../../client";
import { Workspace } from "../workspace";

export type DocsPage = { id: number; title: string };

export class Docs {
  constructor(
    public id: number,
    public name: string,
    public workspace: Workspace,
    public pages: DocsPage[]
  ) {}
}

/**
 * Creates a Docs app. It starts with one untitled page, like one made in the
 * sidebar.
 */
export async function createDocs(
  name: string,
  workspace: Workspace
): Promise<Docs> {
  const response: any = await getClient(workspace.user).post(
    `applications/workspace/${workspace.id}/`,
    { name, type: "docs", init_with_data: true }
  );
  return new Docs(
    response.data.id,
    response.data.name,
    workspace,
    response.data.pages
  );
}

export async function createDocsPage(
  docs: Docs,
  title: string
): Promise<DocsPage> {
  const response: any = await getClient(docs.workspace.user).post(
    `docs/${docs.id}/pages/`,
    { title }
  );
  docs.pages.push(response.data);
  return response.data;
}
