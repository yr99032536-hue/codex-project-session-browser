import { expect, it } from "bun:test";
import * as crypto from "node:crypto";
import * as fs from "node:fs/promises";
import * as os from "node:os";
import * as path from "node:path";
import { type CatalogueMetadata, exportResumeNumbering, sourceCatalogueId } from "../manager/export-resume-numbering";

const nativeId = "01a10894-ea55-7051-8ac7-a506f5815ae5";
const otherId = "01a107ab-221e-7982-8995-8affe138a8d7";
const sourceId = "01a00ffc-ec76-7000-a764-cb950a7f69db";

async function fixture(run: (home: string, policyFile: string, policy: Record<string, unknown>) => Promise<void>) {
	const directory = await fs.mkdtemp(path.join(os.tmpdir(), "resume-numbering-export-"));
	try {
		const home = path.join(directory, "codex");
		await fs.mkdir(home);
		await Bun.write(path.join(home, ".codex-global-state.json"), JSON.stringify({ "local-projects": {}, "thread-project-assignments": {} }));
		const policyFile = path.join(directory, "policy.json");
		const policy = { version: 1, assignments: [], resumeOrganization: {
			version: 1, codexHome: home, projects: {
				robot: { name: "Robot", rootPaths: ["/robot"], automaticSessionNumbers: true },
				other: { name: "Other", rootPaths: ["/other"], automaticSessionNumbers: true },
			}, projectOrder: ["robot", "other"], defaultProjectId: "other",
		} };
		await Bun.write(policyFile, JSON.stringify(policy));
		await run(home, policyFile, policy);
	} finally {
		await fs.rm(directory, { recursive: true, force: true });
	}
}

function native(overrides: Partial<CatalogueMetadata> = {}): CatalogueMetadata {
	return { id: nativeId, title: "1. Native title", cwd: "/robot", archived: false, origin: "codex", source: nativeId, ...overrides };
}

it("uses the existing CLI's deterministic synthetic catalogue identity", () => {
	expect(sourceCatalogueId(sourceId)).toBe("afdfb04f-63be-5cd6-ace6-e854bf658565");
});

it("exports final CLI numbering and preserves execution cwd without exporting message fields", async () => {
	await fixture(async (home, policyFile) => {
		const rows = [native({ pickerCwd: "/robot" })];
		const snapshot = await exportResumeNumbering({ codexHome: home, policyFile, load: async () => rows, now: () => new Date("2026-10-29T01:00:00Z") });
		expect(snapshot.entries).toEqual([{ threadId: nativeId, catalogueId: nativeId, number: 1, title: "1. Native title", cwd: "/robot", pickerCwd: "/robot", projectId: "robot", origin: "codex" }]);
		expect(snapshot.generation).toBe("2026-10-29T01:00:00.000Z");
		expect(snapshot.policyDigest).toBe(crypto.createHash("sha256").update(await Bun.file(policyFile).text()).digest("hex"));
		expect(Object.keys(snapshot.entries[0]).sort()).toEqual(["catalogueId", "cwd", "number", "origin", "pickerCwd", "projectId", "threadId", "title"]);
		expect(snapshot.nativeCount).toBe(1);
		expect(rows[0].title).toBe("1. Native title");
	});
});

it("resolves a shared source alias and reserves synthetic GJC numbers without inventing native UUIDs", async () => {
	await fixture(async (home, policyFile, policy) => {
		policy.assignments = [{ codexHome: home, catalogueId: sourceCatalogueId(sourceId), projectId: "robot", number: 4 }];
		await Bun.write(policyFile, JSON.stringify(policy));
		const fakeId = sourceCatalogueId("different-original");
		const rows = [
			native({ title: "4. Shared title", cwd: "/tmp", pickerCwd: "/robot", origin: "shared", connection: { threadId: nativeId, codexHome: home, sourceSessionId: sourceId } }),
			native({ id: fakeId, source: "/not/a/native/thread.jsonl", title: "1. GJC original", origin: "gjc" }),
		];
		const snapshot = await exportResumeNumbering({ codexHome: home, policyFile, load: async () => rows });
		expect(snapshot.entries).toHaveLength(1);
		expect(snapshot.entries[0]).toMatchObject({ threadId: nativeId, number: 4, projectId: "robot", cwd: "/tmp", pickerCwd: "/robot" });
		expect(snapshot.projects.robot.reservations).toEqual([
			{ catalogueId: fakeId, number: 1, origin: "gjc" },
			{ catalogueId: nativeId, number: 4, origin: "shared", threadId: nativeId },
		]);
		expect(snapshot.catalogueCount).toBe(2);
		expect(snapshot.nativeCount).toBe(1);
	});
});

it("uses explicit desktop assignments before root inference and the default for ambiguous roots", async () => {
	await fixture(async (home, policyFile) => {
		await Bun.write(path.join(home, ".codex-global-state.json"), JSON.stringify({ "thread-project-assignments": { [nativeId]: { projectKind: "local", projectId: "other" } } }));
		const snapshot = await exportResumeNumbering({ codexHome: home, policyFile, load: async () => [native(), native({ id: otherId, source: otherId, cwd: "/tmp" })] });
		expect(snapshot.entries.map(row => row.projectId)).toEqual(["other", "other"]);
	});
});

it("does not emit archived, unavailable or unnumbered conversations as writable native entries", async () => {
	await fixture(async (home, policyFile) => {
		const rows = [
			native({ archived: true }),
			native({ id: otherId, source: otherId, unavailable: "missing-storage" }),
			native({ id: sourceId, source: sourceId, title: "No number" }),
		];
		const snapshot = await exportResumeNumbering({ codexHome: home, policyFile, load: async () => rows });
		expect(snapshot.entries).toEqual([]);
		expect(snapshot.projects.robot.reservations).toEqual([{ catalogueId: otherId, number: 1, origin: "codex" }]);
		expect(snapshot.catalogueCount).toBe(3);
		expect(snapshot.activeCatalogueCount).toBe(2);
	});
});

it("rejects changed native identities rather than writing to an unrelated UUID", async () => {
	await fixture(async (home, policyFile) => {
		await expect(exportResumeNumbering({ codexHome: home, policyFile, load: async () => [native({ source: otherId })] })).rejects.toThrow("source identity changed");
		await expect(exportResumeNumbering({ codexHome: home, policyFile, load: async () => [native({ origin: "shared", connection: { threadId: otherId, codexHome: home } })] })).rejects.toThrow("binding identity changed");
	});
});

it("rejects a policy modified while loading instead of emitting partial numbering", async () => {
	await fixture(async (home, policyFile, policy) => {
		await expect(exportResumeNumbering({ codexHome: home, policyFile, load: async () => {
			await Bun.write(policyFile, JSON.stringify({ ...policy, changed: true }));
			return [native()];
		} })).rejects.toThrow("changed during export");
	});
});

it("rejects changed desktop project assignments while loading", async () => {
	await fixture(async (home, policyFile) => {
		await expect(exportResumeNumbering({ codexHome: home, policyFile, load: async () => {
			await Bun.write(path.join(home, ".codex-global-state.json"), JSON.stringify({ "thread-project-assignments": { [nativeId]: { projectKind: "local", projectId: "other" } } }));
			return [native()];
		} })).rejects.toThrow("changed during export");
	});
});

it("rejects a Codex home symlink retargeted during loading", async () => {
	await fixture(async (home, policyFile) => {
		const link = path.join(path.dirname(home), "selected-home");
		const alternate = path.join(path.dirname(home), "alternate-home");
		await fs.mkdir(alternate);
		await fs.symlink(home, link);
		await expect(exportResumeNumbering({ codexHome: link, policyFile, load: async () => {
			await fs.unlink(link);
			await fs.symlink(alternate, link);
			return [native()];
		} })).rejects.toThrow("changed during export");
	});
});
