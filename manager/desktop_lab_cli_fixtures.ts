import * as fs from "node:fs/promises";
import * as os from "node:os";
import * as path from "node:path";
import {pathToFileURL} from "node:url";
import {exportResumeNumbering} from "./export-resume-numbering";

const lab = await fs.realpath(process.argv[2]);
if (!(await Bun.file(path.join(lab, "LAB_ONLY.json")).exists())) throw new Error("Not an isolated lab");
const managed = await fs.realpath(path.join(os.homedir(), ".local/share/gjc-shared-session"));
const {applyCatalogueProjects} = await import(pathToFileURL(path.join(managed, "resume-organization.ts")).href);
const project = "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee";
const id = (n: number) => `00000000-0000-4000-8000-${String(n).padStart(12,"0")}`;
const titles = new Map([[1,"기존 대화 하나"],[3,"기존 대화 셋"],[10,"기존 대화 열"],[11,"새로 만든 대화"]]);
const directory = await fs.mkdtemp(path.join(lab,"catalogue-fixture-"));
try {
  const home = path.join(directory,"codex"), policyFile = path.join(directory,"policy.json");
  await fs.mkdir(home);
  await Bun.write(path.join(home,".codex-global-state.json"),JSON.stringify({"local-projects":{},"thread-project-assignments":{}}));
  const assignments = Array.from({length:10},(_,i)=>({codexHome:home,catalogueId:id(i+1),projectId:project,number:i+1}));
  const policy = {version:1,assignments,resumeOrganization:{version:1,codexHome:home,defaultProjectId:project,
    projects:{[project]:{name:"Numbering lab",rootPaths:["/workspace"],automaticSessionNumbers:true}},projectOrder:[project]}};
  const row = (n: number) => ({id:id(n),title:titles.get(n)??`Reserved GJC ${n}`,preview:"",cwd:"/workspace",
    createdAt:`2026-10-${String(n).padStart(2,"0")}T00:00:00Z`,updatedAt:"2026-10-29T00:00:00Z",archived:false,
    origin:titles.has(n)?"codex":"gjc",source:titles.has(n)?id(n):`/fixture/gjc-${n}.jsonl`});
  let rows = Array.from({length:10},(_,i)=>row(i+1));
  const stages:Record<string,unknown>={}, observations:unknown[]=[];
  async function capture(name:string) {
    await Bun.write(policyFile,JSON.stringify(policy));
    const before = JSON.stringify(rows), policyBefore = await Bun.file(policyFile).text();
    const numbered = await applyCatalogueProjects(rows,home,assignments,(value:string)=>value,policyFile);
    const snapshot = await exportResumeNumbering({codexHome:home,policyFile,load:async()=>numbered});
    if(JSON.stringify(rows)!==before || await Bun.file(policyFile).text()!==policyBefore) throw Error("CLI fixture projection mutated its inputs");
    const entries=snapshot.entries.map(entry=>({threadId:entry.threadId,localProjectId:project,linkedProjectId:"g-p-numbering-lab",
      number:entry.number,title:`${entry.number}.${titles.get(Number(entry.threadId.slice(-12)))}`}));
    stages[name]={version:1,policyDigest:snapshot.policyDigest,generatedAt:0,entries};
    observations.push({stage:name,numbers:entries.map(entry=>entry.number),reservations:snapshot.projects[project].reservations.length});
    return entries;
  }
  const initial=await capture("initial");
  if(JSON.stringify(initial.map(entry=>entry.number))!=="[1,3,10]") throw Error("Unexpected initial numbering");
  rows=[...rows,row(11)];
  const added=await capture("new-number");
  if(added.find(entry=>entry.threadId===id(11))?.number!==11) throw Error("New conversation did not receive the next CLI number");
  assignments[1].number=11;
  assignments.push({codexHome:home,catalogueId:id(11),projectId:project,number:2});
  const renumbered=await capture("renumber");
  if(JSON.stringify(renumbered.map(entry=>entry.number))!=="[1,2,3,10]") throw Error("Unexpected shared renumbering");
  stages.stale=structuredClone(stages.renumber);
  stages.malformed=structuredClone(stages.renumber);
  (stages.malformed as {entries:unknown[]}).entries.push({threadId:id(12),localProjectId:project,linkedProjectId:"g-p-numbering-lab",number:2,title:"2.중복 번호"});
  await Bun.write(path.join(lab,"fixture-stages-cli.json"),JSON.stringify(stages),{mode:0o600});
  await Bun.write(path.join(lab,"cli-fixture-report.json"),JSON.stringify({passed:true,sourceModule:path.join(managed,"resume-organization.ts"),
    syntheticMetadataOnly:true,livePolicyModified:false,observations},null,2),{mode:0o600});
  process.stdout.write(JSON.stringify({passed:true,observations})+"\n");
} finally {
  await fs.rm(directory,{recursive:true,force:true});
}
