import {THt as loadReact, wHt as loadCompiler, wPt as loadJsx, xPt as loadDom} from "./app-shared-4e399e5cd216.js";
import {taskIdentity as cnpbTaskIdentity, sortManagedRows as cnpbSort, createUseIndex, validateIndex} from "./desktop-numeric-sort.mjs";

const React = loadReact(), ReactDom = loadDom(), jsx = loadJsx();
const R9n = React, i$ = jsx, I9n = loadCompiler();
const cnpbUseIndex = createUseIndex(React);
const localProjectId = "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee", projectId = "g-p-numbering-lab";
const id = n => `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`;
const keys = [id(10), id(1), id(3), id(90), id(91)];
const tasks = new Map([
  [id(10), {kind:"local",summary:{conversationId:id(10),hostId:"local",title:"10.기존 대화 열",recencyAt:100}}],
  [id(1), {kind:"local",summary:{conversationId:id(1),hostId:"local",title:"1.기존 대화 하나",recencyAt:90}}],
  [id(3), {kind:"local",summary:{conversationId:id(3),hostId:"local",title:"3.기존 대화 셋",recencyAt:80}}],
  [id(90), {kind:"local",summary:{conversationId:id(90),hostId:"local",title:"1.5 비교 — 일반 제목 보존",recencyAt:70}}],
  [id(91), {kind:"local",summary:{conversationId:id(91),hostId:"remote",title:"2.원격 대화 보존",recencyAt:60}}],
]);
let revision = 0, latestItems = [], selectorTaskReads = 0;
const subscribers = new Set();
const notify = () => { revision++; subscribers.forEach(listener => listener()); };
const KT = {}, TNe = {}, B9n = {}, x7n = {}, V9n = {}, Xv = {}, Vm = {}, Z = {}, dg = {};
const page = {hasMore:false,isLoading:false}, store = {get:() => ({projectSortMode:"manual"})};
const Nh = key => `codex:thread:local:${key}`;
const zge = (_get, key) => key;
const Ihe = (_get, key) => tasks.get(key).summary.recencyAt;
const rowSelector = /* SELECTOR */;
function getTask(selector, key) { if (selector !== KT) throw Error("Untracked task read"); selectorTaskReads++; return tasks.get(key); }
function J(selector, parameter) {
  const version = React.useSyncExternalStore(listener => {subscribers.add(listener);return () => subscribers.delete(listener);}, () => revision);
  return React.useMemo(() => selector === B9n ? rowSelector(parameter, {get:getTask}) :
    selector === V9n ? page : null, [selector, parameter, version]);
}
const X = () => null, yd = () => store, CVn = () => null, d9n = () => page;
const Jg = target => `chatgpt:conversation:${target.id}`, xT = value => value;
const wMe = rows => rows;
const A9n = row => row.orderKey != null, k9n = row => [row.key,row], O9n = row => row.key;
const D9n = key => [key,"local"], M9n = row => row.key;
const N9n = (a,b) => b.recencyAt-a.recencyAt;
const P9n = value => ({key:Jg(value),orderKey:Jg(value),kind:"chatgpt",target:value,recencyAt:value.recencyAt});
const g9n = props => props.children;
const s9n = () => null, F9n = () => null, j9n = () => null, t$ = () => null, aG = () => null;
const Y = props => props.defaultMessage, Hs = props => props.children, YX = () => null;
const zZ = () => null, Ohe = () => {throw Error("Unexpected saved-order write");};
function Sq(props) {
  latestItems = props.items;
  const shown = props.expanded ? props.items : props.items.slice(0,props.maxItems);
  return React.createElement("div", {},
    React.createElement("ol", {id:"lab-list"}, ...shown.map(row => React.createElement("li", {key:row.key,"data-key":row.key},
      row.kind === "chatgpt" ? row.target.title : tasks.get(row.threadKey).summary.title))),
    React.createElement("button", {id:"lab-expand", onClick:() => props.onExpandedChange(!props.expanded)}, "모두 표시"));
}

/* COMPONENT */

export async function run() {
  document.documentElement.lang = "ko";
  const panel = document.createElement("main");
  panel.style.cssText = "position:fixed;inset:0;z-index:2147483647;background:#f7f8fa;color:#16191e;padding:36px;font:18px sans-serif;overflow:auto";
  const heading = document.createElement("h1");heading.textContent = "격리 테스트 · 연결형 프로젝트 번호 정렬";
  const note = document.createElement("p");note.textContent = "합성 대화 메타데이터 / 실제 앱의 수정된 목록 함수와 React 메모 캐시 실행 / 원본 프로필 접근 없음";
  const results = document.createElement("pre");results.style.fontSize="14px";
  const mount = document.createElement("div");
  panel.append(heading,note,mount,results);document.body.append(panel);
  const root = ReactDom.createRoot(mount), checks = [], events = [];
  const actualBundle = await import("./app-primary-d5249963d7d5.js");
  checks.push({name:"loaded patched primary bundle matches tested component exactly",passed:
    actualBundle.__cnpbLabComponentSource() === T9n.toString()});
  const baseProps = {ariaLabel:"Numbering lab", conversations:[{id:"cloud",title:"ChatGPT 대화 — 위치 보존",recencyAt:95}],
    localProjectId,localThreadKeys:keys,navigationListId:`chatgpt:unified-project:${projectId}:recent`,
    projectId,projectTitle:"번호 정렬 시험",renderConversation:() => null,sortMode:"updated_at",presentation:"sidebar"};
  let props = baseProps;
  const render = () => root.render(React.createElement(T9n,props));
  const pause = delay => new Promise(resolve => setTimeout(resolve,delay));
  const numbers = () => latestItems.filter(row => row.managedIdentity?.hostId === "local" &&
    [id(1),id(3),id(10),id(11)].includes(row.managedIdentity.threadId) && /^\d+\./.test(row.managedIdentity.title))
    .map(row => Number(row.managedIdentity.title.split(".")[0]));
  async function waitFor(name, test, timeout=4500) {
    const start=Date.now();while(!test() && Date.now()-start<timeout) await pause(40);
    const passed=Boolean(test());checks.push({name,passed});
    events.push({name,numbers:numbers(),rows:latestItems.map(row=>row.key)});
    results.textContent=checks.map(check=>`${check.passed?"PASS":"FAIL"} ${check.name}`).join("\n");
    if(!passed) throw Error(`Failed: ${name}`);
  }
  await globalThis.codexNumberingLabFixtures.advance("initial");
  const index = await globalThis.codexNumberingReadOnly.read();
  checks.push({name:"read-only preload → main → isolated index bridge",passed:validateIndex(index)!==null});
  render();
  await waitFor("initial 1, 3, 10 numeric ordering (not lexical)",()=>JSON.stringify(numbers())==="[1,3,10]");
  await waitFor("cloud, natural numeric title, remote row slots preserved",()=>
    latestItems[1]?.kind==="chatgpt" && latestItems[4]?.threadKey===id(90) && latestItems[5]?.threadKey===id(91));
  checks.push({name:"task summary read through tracked selector",passed:selectorTaskReads>=5});
  tasks.set(id(11),{kind:"local",summary:{conversationId:id(11),hostId:"local",title:"새 대화 — 아직 번호 없음",recencyAt:110}});
  props={...props,localThreadKeys:[id(11),...keys]};notify();render();
  await waitFor("new unnumbered conversation remains visible",()=>latestItems[0]?.threadKey===id(11));
  tasks.set(id(11),{kind:"local",summary:{conversationId:id(11),hostId:"local",title:"11.새로 만든 대화",recencyAt:110}});
  await globalThis.codexNumberingLabFixtures.advance("new-number");notify();
  await waitFor("new conversation sorts automatically after shared number arrives",()=>JSON.stringify(numbers())==="[1,3,10,11]");
  tasks.set(id(11),{kind:"local",summary:{conversationId:id(11),hostId:"local",title:"2.새로 만든 대화",recencyAt:110}});
  await globalThis.codexNumberingLabFixtures.advance("renumber");notify();
  await waitFor("renumbering reacts without remount or restart",()=>JSON.stringify(numbers())==="[1,2,3,10]");
  const sorted=latestItems;
  props={...props,navigationListId:`pinned:${projectId}`};render();
  await waitFor("pinned/custom view retains app ordering",()=>latestItems[0]?.threadKey===id(11)&&latestItems!==sorted);
  props={...props,navigationListId:`chatgpt:unified-project:${projectId}:recent`,presentation:"project"};render();
  await waitFor("project table excluded from sidebar patch",()=>latestItems[0]?.threadKey===id(11));
  props={...props,presentation:"sidebar"};render();
  await waitFor("default linked sidebar sorts again",()=>JSON.stringify(numbers())==="[1,2,3,10]");
  await globalThis.codexNumberingLabFixtures.advance("stale");
  await waitFor("stale numbering index falls back to original app ordering",()=>latestItems[0]?.threadKey===id(11));
  await globalThis.codexNumberingLabFixtures.advance("malformed");
  await pause(1100);
  checks.push({name:"duplicate number index rejected",passed:latestItems[0]?.threadKey===id(11)&&validateIndex(await globalThis.codexNumberingReadOnly.read())===null});
  await globalThis.codexNumberingLabFixtures.advance("renumber");
  await waitFor("valid index recovers automatically",()=>JSON.stringify(numbers())==="[1,2,3,10]");
  const expand=mount.querySelector("#lab-expand");expand.click();
  await waitFor("expanded list includes sorted new conversation",()=>mount.querySelectorAll("li").length===7);
  const finalRows=Array.from(mount.querySelectorAll("li"),node=>node.textContent);
  await globalThis.codexNumberingLabFixtures.advance("live-snapshot");
  const liveIndex = await globalThis.codexNumberingReadOnly.read();
  if (!validateIndex(liveIndex)) throw Error("Read-only live metadata snapshot was invalid");
  const groups = Map.groupBy ? Map.groupBy(liveIndex.entries,row=>row.localProjectId) :
    liveIndex.entries.reduce((map,row)=>map.set(row.localProjectId,[...(map.get(row.localProjectId)||[]),row]),new Map());
  let realMetadataGroups=0,realMetadataEntries=0;
  for(const [local, entries] of groups){
    if(entries.length<2)continue;
    const rows=entries.slice().sort((a,b)=>b.number-a.number).map(entry=>({key:`codex:thread:local:${entry.threadId}`,kind:"local",
      managedIdentity:{threadId:entry.threadId,hostId:"local",title:entry.title}}));
    const result=cnpbSort(rows,liveIndex,{presentation:"sidebar",localProjectId:local,projectId:entries[0].linkedProjectId,
      navigationListId:`chatgpt:unified-project:${entries[0].linkedProjectId}:recent`});
    const observed=result.map(row=>liveIndex.entries.find(entry=>entry.threadId===row.managedIdentity.threadId).number);
    if(observed.some((number,i)=>i>0&&observed[i-1]>number))throw Error("Read-only CLI metadata did not sort");
    realMetadataGroups++;realMetadataEntries+=entries.length;
  }
  checks.push({name:"existing CLI metadata numbers and desktop identities sort consistently",passed:realMetadataGroups>0});
  await globalThis.codexNumberingLabFixtures.advance("renumber");
  await pause(1100);
  results.textContent=checks.map(check=>`${check.passed?"PASS":"FAIL"} ${check.name}`).join("\n");
  await pause(120);
  return {passed:checks.every(check=>check.passed),checks,events,finalRows,
    fixtureOnly:true,fullAuthenticatedSidebarTested:false,originalComponent:"T9n",selector:"B9n",selectorTaskReads,
    realMetadataGroups,realMetadataEntries};
}
