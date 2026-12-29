import http from 'k6/http';
import { Counter, Trend } from 'k6/metrics';

const attempted = new Counter('measured_attempted');
const completed = new Counter('measured_completed');
const errors = new Counter('measured_errors');
const timeouts = new Counter('measured_timeouts');
const latency = new Trend('measured_latency', true);
const common = {executor: 'constant-arrival-rate', rate: 20, timeUnit: '1s',
                preAllocatedVUs: 16, maxVUs: 16, gracefulStop: '2s'};
export const options = {
  scenarios: {
    warm: {...common, duration: '2s', exec: 'warm'},
    measure: {...common, startTime: '4s', duration: '6s', exec: 'measure'}
  },
  thresholds: {'dropped_iterations{scenario:measure}': ['count>=0']},
  summaryTrendStats: ['p(95)'],
  maxRedirects: 0
};
function request() {
  return http.get('http://127.0.0.1:' + __ENV.PORT + '/quote', {timeout: '1s', redirects: 0});
}
export function warm() { request(); }
export function measure() {
  attempted.add(1);
  const r = request();
  let correct = false;
  try { const b = r.json(); correct = r.status === 200 && b.sku === 'demo' && b.units === 7; } catch (_) {}
  completed.add(r.status > 0 ? 1 : 0);
  errors.add(correct ? 0 : 1);
  timeouts.add(r.error_code === 1050 ? 1 : 0);
  latency.add(r.timings.duration);
}
export function handleSummary(data) {
  return {'metrics.json': JSON.stringify(data.metrics)};
}
