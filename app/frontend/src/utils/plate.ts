/** 12가3456 → 12가 3456 (읽기 쉽게 한글 뒤에 띄어쓰기) */
export function formatPlate(carNum: string): string {
  return carNum.replace(/([가-힣])(\d{4})$/, '$1 $2');
}
