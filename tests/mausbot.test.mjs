import test from 'node:test';
import assert from 'node:assert/strict';
import {execFileSync} from 'node:child_process';
import {specialist} from '../adapters/mausbot.mjs';

test('Python plan to scoped MausBot session, retry and review',async()=>{
  const plan = JSON.parse(execFileSync(process.env.PYTHON || 'python',
    ['-m','linze','--json','store website']).toString());
  const calls=[];
  const web=specialist('web',{endpoint:'https://unit.invalid',token:'fake',tenant:'test',
    fetch: async(url,opts)=>{
      calls.push({url,opts});
      return Response.json({id:'r1',kind:'message',status:opts.body?'running':'completed',reply:'draft'});
    }});
  await web.assign(plan,'website only');
  await web.assign(plan,'website only');
  assert.equal(calls[0].opts.headers.get('idempotency-key'),plan.id+'-web');
  assert.equal(calls[1].opts.headers.get('idempotency-key'),plan.id+'-web');
  assert.ok(!calls[0].opts.body.includes('store'));
  assert.equal((await web.check('r1')).readyForReview,true);
  await assert.rejects(web.check('../bad'));
  assert.equal(calls.length,3);
});
