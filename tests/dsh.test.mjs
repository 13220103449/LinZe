import test from 'node:test';
import assert from 'node:assert/strict';
import {readDshSkill} from '../adapters/dsh.mjs';
test('read a selected text definition only',async()=>{
 const ctx={skills:{get:async(name)=>({name,invocation:{modelInvocable:true,userInvocable:name==='sample'},content:'test'})}};
 assert.match((await readDshSkill(ctx,'sample')).text,/name: sample/);
 await assert.rejects(readDshSkill(ctx,'blocked'));
 await assert.rejects(readDshSkill(ctx,'../bad'));
});
