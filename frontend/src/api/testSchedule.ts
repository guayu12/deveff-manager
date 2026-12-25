import type { TestScheduleStatus } from './types';

const beijingDateTime = new Intl.DateTimeFormat('sv-SE', {
  timeZone: 'Asia/Shanghai',
  year: 'numeric', month: '2-digit', day: '2-digit',
  hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23',
});

export function beijingInput(value?: string | null) {
  return value ? beijingDateTime.format(new Date(value)).replace(' ', 'T') : '';
}

export function testResultText(value: TestScheduleStatus) {
  const first = value.returned_from_uat ? '首次' : '';
  switch (value.status) {
    case 'due': return '今日应提测';
    case 'overdue': return `已延期 ${value.days} 天`;
    case 'early': return `${first}提前 ${value.days} 天提测`;
    case 'late': return `${first}晚 ${value.days} 天提测`;
    case 'on_time': return `${first}按期提测`;
    case 'recorded': return '已记提测';
    case 'unrecorded': return '时间未记录';
    case 'pending': return '未提测';
  }
}

export function describeTestDelta(days: number) {
  return days < 0 ? `提前 ${-days} 天` : days > 0 ? `晚 ${days} 天` : '按期提测';
}
