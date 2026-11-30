import test from 'node:test';
import assert from 'node:assert/strict';
import {activity} from '../../desktop/shared/activity.js';
test('permission status is explicit and task duration is not invented',()=>{
 const r={state:'live',created_ms:1,status_ms:60000,status:{state:'blocked',kind:'permission'}};
 assert.equal(activity(r,120000).kind,'Permission needed');
 assert.equal(activity(r,120000).timing,'Last status 1m ago');
 assert.equal(activity({...r,status_ms:null},120000).timing,'Status time unavailable');
 assert.equal(activity({...r,status_ms:999999},120000).timing,'Status time unavailable');
});
test('stale reports do not claim a loop or disconnect; errors remain explicit',()=>{
 const r={state:'live',status_ms:1,status:{state:'working'}};
 assert.equal(activity(r,99999999).health,'Status available');
 assert.equal(activity(r,99999999,'Connection failed').health,'Status unavailable');
 assert.equal(activity({...r,state:'finished'}).health,'Conversation ended');
 assert.equal(activity(null).health,'No conversation');
});

import {streamStatus} from '../../desktop/shared/activity.js';
test('finished replies stay passive even with a stale permission kind',()=>{
 const lead={state:'live',status:{state:'done',kind:'permission'}};
 const summary=streamStatus(lead,[]);
 assert.equal(summary.label,'Turn finished');
 assert.equal(summary.action,'No input requested');
 assert.equal(summary.attention,false);
 assert.equal(streamStatus(lead,[{state:'finished',status:'blocked'}]).attention,false);
});
test('a live permission request and concurrent test evidence remain distinct',()=>{
 const lead={state:'live',status:'working'};
 const child={state:'live',status:{state:'blocked',kind:'permission',msg:'Allow command?'}};
 const summary=streamStatus(lead,[child],{current:'Running browser',last:'Check unit passed'});
 assert.equal(summary.label,'Permission needed');
 assert.equal(summary.current,'Running browser');
 assert.equal(summary.last,'Check unit passed');
 assert.match(summary.action,/Allow command/);
 assert.equal(streamStatus(null,[],{},'Offline').label,'Status unavailable');
});
