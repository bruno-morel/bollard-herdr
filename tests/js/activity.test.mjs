import test from 'node:test';
import assert from 'node:assert/strict';
import {activity} from '../../desktop/shared/activity.js';
test('desktop puts the request in report and exposes the time the agent became blocked',()=>{
 const row={state:'live',status:'blocked',report:{state:'blocked',kind:'auth',msg:'Sign in to the CLI'},status_ms:60000};
 const result=activity(row,360000,'',120000);
 assert.equal(result.message,'Sign in to the CLI');
 assert.equal(result.kind,'Sign-in needed');
 assert.equal(result.waiting,'Waiting 4m');
 assert.equal(activity(row,65000).waiting,'Waiting <1m');
 assert.equal(activity({...row,status_ms:null},65000).waiting,'Wait time unavailable');
 assert.equal(activity({...row,status:'done'}).waiting,null);
 assert.equal(activity({...row,status:'done'}).message,'');
 assert.equal(activity({...row,report:{kind:'permission',title:'Allow the check?'}}).message,'Allow the check?');
});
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
