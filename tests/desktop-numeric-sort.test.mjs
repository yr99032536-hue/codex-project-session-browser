import {test} from "node:test";
import assert from "node:assert/strict";
import {sortManagedRows, taskIdentity, validateIndex} from "../manager/desktop_numeric_sort.mjs";

const project = "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee", linked = "g-p-test";
const id = n => `00000000-0000-4000-8000-${String(n).padStart(12,"0")}`;
const context = {localProjectId:project,projectId:linked,presentation:"sidebar",navigationListId:`chatgpt:unified-project:${linked}:recent`};
const now = 123456789;
const entry = n => ({threadId:id(n),localProjectId:project,linkedProjectId:linked,number:n,title:`${n}.Task ${n}`});
const index = entries => ({version:1,policyDigest:"a".repeat(64),generatedAt:now,entries});
const row = n => ({key:`codex:thread:local:${id(n)}`,kind:"local",managedIdentity:{threadId:id(n),hostId:"local",title:`${n}.Task ${n}`}});

test("numeric slot sort preserves mixed cloud and unmanaged rows and input",()=>{
  const cloud={kind:"chatgpt",key:"chatgpt:conversation:a"},unmanaged=row(2);
  const rows=[row(10),cloud,row(1),unmanaged,row(3)];
  const output=sortManagedRows(rows,index([entry(1),entry(3),entry(10)]),context,now);
  assert.deepEqual(output,[rows[2],cloud,rows[4],unmanaged,rows[0]]);
  assert.equal(rows[0].managedIdentity.threadId,id(10));
  assert.equal(sortManagedRows(output,index([entry(1),entry(3),entry(10)]),context,now),output);
});

test("strict ownership and exact live title exclude natural numeric names",()=>{
  const rows=[row(10),row(1),row(3)];rows[1].managedIdentity.title="1.5 comparison";
  const output=sortManagedRows(rows,index([entry(1),entry(3),entry(10)]),context,now);
  assert.equal(output[1],rows[1]);assert.equal(output[0],rows[2]);
});

test("other project, host, cloud and sidebar contexts are excluded",()=>{
  const rows=[row(10),row(1)];
  for(const patch of [{presentation:"project"},{navigationListId:`chatgpt:unified-project:${linked}`},{navigationListId:"pinned:x"},{navigationListId:"section:x"},{localProjectId:id(99)},{projectId:"g-p-other"}]){
    assert.equal(sortManagedRows(rows,index([entry(1),entry(10)]),{...context,...patch},now),rows);
  }
  rows[1].managedIdentity.hostId="remote";
  assert.equal(sortManagedRows(rows,index([entry(1),entry(10)]),context,now),rows);
  assert.equal(taskIdentity({kind:"chatgpt",summary:{hostId:"local"}}),null);
  assert.equal(taskIdentity({kind:"local",summary:{hostId:"remote"}}),null);
});

test("stale, future, invalid, duplicate IDs and duplicate numbers fail closed",()=>{
  const rows=[row(10),row(1)],valid=index([entry(1),entry(10)]);
  for(const value of [null,{}, {...valid,entries:[null]},{...valid,generatedAt:now-60001},{...valid,generatedAt:now+5001},
    {...valid,entries:[entry(1),entry(1)]},{...valid,entries:[entry(1),{...entry(10),number:1,title:"1.Task 10"}]},
    {...valid,entries:[{...entry(1),number:NaN}]},{...valid,entries:[{...entry(1),title:"2.Wrong number"}]}]){
    assert.equal(validateIndex(value,now),null);
    assert.equal(sortManagedRows(rows,value,context,now),rows);
  }
});

test("new conversation becomes eligible only after number and exact title match",()=>{
  const rows=[row(11),row(3),row(1)],before=index([entry(1),entry(3)]);
  let result=sortManagedRows(rows,before,context,now);
  assert.deepEqual(result,[rows[0],rows[2],rows[1]]);
  result=sortManagedRows(rows,index([entry(1),entry(3),entry(11)]),context,now);
  assert.deepEqual(result,[rows[2],rows[1],rows[0]]);
});

test("duplicate rendered identity and key mismatch never reorder ambiguous rows",()=>{
  const rows=[row(10),row(1),row(1)];
  assert.equal(sortManagedRows(rows,index([entry(1),entry(10)]),context,now),rows);
  const distinct=[row(10),row(1)];distinct[1].key="codex:thread:remote:"+id(1);
  assert.equal(sortManagedRows(distinct,index([entry(1),entry(10)]),context,now),distinct);
});
