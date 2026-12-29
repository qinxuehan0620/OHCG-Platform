const storage = new LocalStorage();

@Entry(storage)
@Component
struct TelemetryCard {
  @LocalStorageProp('alarm') alarm: boolean = false;

  build() {
    Column({ space: 6 }) {
      Text('OHCG · 模拟遥测').fontSize(13).fontWeight(FontWeight.Bold).fontColor('#70D8FF')
      Text(this.alarm ? '33.6 V' : '28.4 V').fontSize(23).fontWeight(FontWeight.Bold).fontColor('#FFFFFF')
      Text(this.alarm ? '母线电压过高' : '母线电压正常')
        .fontSize(13).fontColor(this.alarm ? '#FFAB94' : '#60E8C2')
      Text(this.alarm ? '设备温度 46.5 ℃' : '设备温度 32.0 ℃').fontSize(13).fontColor('#FFFFFF')
      Text(this.alarm ? '点击恢复' : '点击模拟越限').fontSize(11).fontColor('#A3BCD9')
    }
    .width('100%')
    .height('100%')
    .justifyContent(FlexAlign.Center)
    .backgroundColor('#102A46')
    .onClick(() => {
      postCardAction(this, {
        action: 'message',
        params: { mode: this.alarm ? 'normal' : 'alarm' }
      });
    })
  }
}
