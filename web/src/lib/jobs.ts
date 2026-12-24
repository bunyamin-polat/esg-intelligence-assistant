import type { Job } from '../api'

/** A build that has not ended: it waits in line or runs. */
export const WAITING: Job['state'][] = ['queued', 'running']
