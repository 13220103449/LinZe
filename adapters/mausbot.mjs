// Only the host can supply a scoped backend connection. No automatic dispatch.
import {createSessionClient} from '../vendor/mausbot/session.mts';

export function specialist(role, connection) {
  const client = createSessionClient(connection);
  return {
    async assign(plan, goalExcerpt) {
      if (plan.schema !== 'linze.task.v1' || plan.status !== 'planned' ||
          !/^[a-f0-9]{32}$/.test(plan.id)) throw Error('Expected a LinZe plan');
      const task = plan.tasks.find(t => t.role === role);
      if (!task || !goalExcerpt?.trim()) throw Error('Missing role or explicit brief');
      const message = JSON.stringify({role, goal: goalExcerpt, brief: task.brief});
      return client.send({message}, {idempotencyKey: plan.id + '-' + role});
    },
    async check(id) {
      const run = await client.get(id);
      if (run.id !== id) throw Error('Mismatched run');
      return {id, upstream:run.status, readyForReview: run.status === 'completed'
        && run.kind === 'message' && Boolean(run.reply?.trim()), draft:run.reply};
    }
  };
}
