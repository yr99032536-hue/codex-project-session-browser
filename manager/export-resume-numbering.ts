import * as crypto from "node:crypto";
import * as fs from "node:fs/promises";
import * as os from "node:os";
import * as path from "node:path";
import * as url from "node:url";

interface Metadata {
	[key: string]: unknown;
}

export interface CatalogueMetadata {
	id: string;
	title: string;
	cwd: string;
	archived: boolean;
	origin: "codex" | "shared" | "gjc";
	source: string;
	pickerCwd?: string;
	unavailable?: string;
	connection?: { threadId: string; codexHome: string; sourceSessionId?: string };
}

export interface NumberedEntry {
	threadId: string;
	catalogueId: string;
	number: number;
	title: string;
	cwd: string;
	pickerCwd?: string;
	projectId: string;
	origin: "codex" | "shared";
}

export interface Reservation {
	catalogueId: string;
	number: number;
	origin: CatalogueMetadata["origin"];
	threadId?: string;
}

export interface ProjectMetadata {
	id: string;
	name: string;
	rootPaths: string[];
	automaticSessionNumbers: boolean;
	reservations: Reservation[];
}

export interface NumberingSnapshot {
	version: 1;
	codexHome: string;
	policyDigest: string;
	generation: string;
	entries: NumberedEntry[];
	nativeCount: number;
	catalogueCount: number;
	activeCatalogueCount: number;
	projects: Record<string, ProjectMetadata>;
	order: string[];
}

export interface ExportOptions {
	codexHome?: string;
	policyFile?: string;
	cwd?: string;
	load?: (cwd: string, codexHome: string) => Promise<CatalogueMetadata[]>;
	now?: () => Date;
}

const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

function object(value: unknown, label: string): Metadata {
	if (!value || typeof value !== "object" || Array.isArray(value)) throw new Error(`Invalid ${label}`);
	return value as Metadata;
}

function digest(text: string): string {
	return crypto.createHash("sha256").update(text).digest("hex");
}

export function sourceCatalogueId(sourceSessionId: string): string {
	const hash = digest(`gjc-catalogue:${sourceSessionId}`);
	return `${hash.slice(0, 8)}-${hash.slice(8, 12)}-5${hash.slice(13, 16)}-a${hash.slice(17, 20)}-${hash.slice(20, 32)}`;
}

async function desktopMetadata(codexHome: string): Promise<Metadata> {
	for (const suffix of ["", ".bak"]) {
		try {
			const state = object(await Bun.file(path.join(codexHome, `.codex-global-state.json${suffix}`)).json(), "desktop state");
			return {
				projects: object(state["local-projects"] ?? {}, "desktop projects"),
				assignments: object(state["thread-project-assignments"] ?? {}, "desktop assignments"),
			};
		} catch {}
	}
	return { projects: {}, assignments: {} };
}

async function loadManagedCatalogue(cwd: string, codexHome: string): Promise<CatalogueMetadata[]> {
	const managedRoot = path.join(os.homedir(), ".local/share/gjc-shared-session");
	const resolverPath = path.join(managedRoot, "shared-codex-route.ts");
	if ((await fs.realpath(resolverPath)) !== resolverPath) throw new Error("Shared runtime resolver resolves outside its managed location");
	const resolver = await import(url.pathToFileURL(resolverPath).href);
	if (typeof resolver.readManagedCodexRoute !== "function") throw new Error("Shared runtime resolver contract changed");
	const route = await resolver.readManagedCodexRoute(managedRoot);
	const modulePath = path.join(path.dirname(route.entrypoint), "catalogue.ts");
	if ((await fs.realpath(modulePath)) !== modulePath) throw new Error("Catalogue module resolves outside its managed location");
	const catalogue = await import(url.pathToFileURL(modulePath).href);
	if (typeof catalogue.defaultCatalogueOptions !== "function" || typeof catalogue.loadCatalogue !== "function")
		throw new Error("Managed catalogue export contract changed");
	const options = catalogue.defaultCatalogueOptions(cwd);
	if ((await fs.realpath(options.codexHome)) !== codexHome) throw new Error("Codex home changed while resolving the catalogue");
	const entries: unknown = await catalogue.loadCatalogue({ ...options, cwd, codexHome });
	if (!Array.isArray(entries)) throw new Error("Managed catalogue returned an incomplete listing");
	return entries as CatalogueMetadata[];
}

export async function exportResumeNumbering(options: ExportOptions = {}): Promise<NumberingSnapshot> {
	const homePath = () => path.resolve(options.codexHome ?? process.env.CODEX_HOME ?? path.join(os.homedir(), ".codex"));
	const requestedHome = homePath();
	const codexHome = await fs.realpath(requestedHome);
	const policyFile = options.policyFile ?? path.join(os.homedir(), ".gjc", "catalogue-projects.json");
	const policyText = await Bun.file(policyFile).text();
	const policy = object(JSON.parse(policyText), "catalogue policy");
	if (policy.version !== 1 || !Array.isArray(policy.assignments)) throw new Error("Unsupported catalogue policy");
	const organization = object(policy.resumeOrganization, "resume organization");
	if (organization.version !== 1 || organization.codexHome !== codexHome)
		throw new Error("Resume organization belongs to a different Codex home");
	const projectValues = object(organization.projects, "organization projects");
	const desktop = await desktopMetadata(codexHome);
	const assignments = new Map<string, Metadata>();
	for (const value of policy.assignments) {
		const assignment = object(value, "catalogue assignment");
		if (assignment.codexHome !== codexHome) continue;
		if (typeof assignment.catalogueId !== "string" || typeof assignment.projectId !== "string" || assignments.has(assignment.catalogueId))
			throw new Error("Invalid catalogue assignment identity");
		assignments.set(assignment.catalogueId, assignment);
	}
	const projects: Record<string, ProjectMetadata> = {};
	for (const [projectId, value] of Object.entries(projectValues)) {
		const project = object(value, "organization project");
		if (typeof project.name !== "string" || !Array.isArray(project.rootPaths)) throw new Error("Invalid organization project metadata");
		projects[projectId] = {
			id: projectId,
			name: project.name,
			rootPaths: project.rootPaths.filter((root): root is string => typeof root === "string" && path.isAbsolute(root)),
			automaticSessionNumbers: project.automaticSessionNumbers === true,
			reservations: [],
		};
	}
	if (!Array.isArray(organization.projectOrder) || !organization.projectOrder.every(value => typeof value === "string"))
		throw new Error("Invalid project order");
	const order = organization.projectOrder as string[];
	const rows = await (options.load ?? loadManagedCatalogue)(await fs.realpath(options.cwd ?? process.cwd()), codexHome);
	const entries: NumberedEntry[] = [];
	const seen = new Set<string>();
	const desktopAssignments = object(desktop.assignments, "desktop assignments");
	for (const row of rows) {
		if (typeof row.id !== "string" || !uuid.test(row.id) || seen.has(row.id)) throw new Error("Invalid or duplicate catalogue identity");
		seen.add(row.id);
		if (typeof row.title !== "string" || typeof row.cwd !== "string" || !path.isAbsolute(row.cwd) ||
			!(["codex", "shared", "gjc"] as string[]).includes(row.origin) || typeof row.archived !== "boolean")
			throw new Error("Invalid catalogue row metadata");
		if (row.archived) continue;
		const match = /^([0-9]+)\.\s*(\S.*)$/s.exec(row.title.trim());
		const number = match ? Number(match[1]) : 0;
		if (!Number.isSafeInteger(number) || number < 1) continue;
		const alias = row.connection?.sourceSessionId ? sourceCatalogueId(row.connection.sourceSessionId) : undefined;
		const assignment = assignments.get(row.id) ?? (alias ? assignments.get(alias) : undefined);
		let projectId = assignment?.projectId;
		if (!assignment) {
			const value = desktopAssignments[row.id];
			const explicit = value && typeof value === "object" ? object(value, "desktop assignment") : {};
			const candidates = Object.values(projects).filter(project => project.rootPaths.includes(row.cwd));
			projectId = explicit.projectKind === "local" && typeof explicit.projectId === "string"
				? explicit.projectId
				: candidates.length === 1 ? candidates[0].id : organization.defaultProjectId;
			if (typeof projectId !== "string" || !projects[projectId]?.automaticSessionNumbers) continue;
		}
		if (typeof projectId !== "string" || !projects[projectId]) continue;
		let threadId: string | undefined;
		if (row.origin !== "gjc") {
			if (row.origin === "codex" && row.source !== row.id) throw new Error("Native catalogue source identity changed");
			if (row.origin === "shared" && (!row.connection || row.connection.threadId !== row.id || row.connection.codexHome !== codexHome))
				throw new Error("Shared catalogue binding identity changed");
			if (!row.unavailable) threadId = row.id;
		}
		projects[projectId].reservations.push({ catalogueId: row.id, number, origin: row.origin, ...(threadId ? { threadId } : {}) });
		if (!threadId || row.origin === "gjc") continue;
		if (row.pickerCwd !== undefined && (typeof row.pickerCwd !== "string" || !path.isAbsolute(row.pickerCwd)))
			throw new Error("Invalid picker display directory");
		entries.push({
			threadId, catalogueId: row.id, number, title: row.title, cwd: row.cwd,
			...(row.pickerCwd ? { pickerCwd: row.pickerCwd } : {}), projectId, origin: row.origin,
		});
	}
	for (const project of Object.values(projects)) project.reservations.sort((left, right) => left.number - right.number || left.catalogueId.localeCompare(right.catalogueId));
	entries.sort((left, right) => (order.indexOf(left.projectId) - order.indexOf(right.projectId)) || left.number - right.number || left.threadId.localeCompare(right.threadId));
	if (homePath() !== requestedHome || (await fs.realpath(requestedHome)) !== codexHome ||
		(await Bun.file(policyFile).text()) !== policyText || JSON.stringify(await desktopMetadata(codexHome)) !== JSON.stringify(desktop))
		throw new Error("Numbering metadata changed during export; refusing a partial snapshot");
	return {
		version: 1, codexHome, policyDigest: digest(policyText), generation: (options.now ?? (() => new Date()))().toISOString(),
		entries, nativeCount: entries.length, catalogueCount: rows.length,
		activeCatalogueCount: rows.filter(row => !row.archived).length, projects, order,
	};
}

if (import.meta.main) {
	try {
		if (process.argv.length !== 2) throw new Error("Numbering export does not accept arguments");
		process.stdout.write(`${JSON.stringify(await exportResumeNumbering())}\n`);
	} catch (error) {
		process.stderr.write(`Cannot export resume numbering: ${error instanceof Error ? error.message : String(error)}\n`);
		process.exitCode = 1;
	}
}
