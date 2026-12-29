@Entry
@Component
struct Index {
  @State voltage: number = 28.4;

  build() {
    Column({ space: 18 }) {
      Text('OHCG   /   遥测演示').fontSize(15).fontColor('#70D8FF')
      Text('航天遥测监视').fontSize(26).fontWeight(FontWeight.Bold).fontColor('#F2F8FF')
      Column({ space: 12 }) {
        Text('母线电压  ·  P-0001').fontSize(15).fontColor('#A3BCD9')
        Text(this.voltage.toFixed(1) + ' V').fontSize(40).fontWeight(FontWeight.Bold).fontColor('#FFFFFF')
        Text(this.voltage > 32 ? '二级告警 · 电压过高' : '电压正常')
          .fontSize(17).fontColor(this.voltage > 32 ? '#FFAB94' : '#60E8C2')
        Divider().color('#375572').margin({ top: 8, bottom: 8 })
        Text('设备温度  ·  P-0002').fontSize(15).fontColor('#A3BCD9')
        Text(this.voltage > 32 ? '46.5 ℃' : '32.0 ℃').fontSize(24).fontColor('#FFFFFF')
      }
      .width('100%').padding(24).backgroundColor('#102A46').borderRadius(20)
      Button(this.voltage > 32 ? '恢复正常样本' : '模拟电压越限')
        .width('100%').height(48).backgroundColor('#1667BA')
        .onClick(() => {
          this.voltage = this.voltage > 32 ? 28.4 : 33.6;
        })
      Text('模拟数据 · 电压正常范围 20–32 V\n桌面卡片可单独点击切换样本。')
        .fontSize(13).lineHeight(21).fontColor('#A3BCD9').textAlign(TextAlign.Center)
    }
    .width('100%')
    .height('100%')
    .padding(24)
    .justifyContent(FlexAlign.Center)
    .backgroundColor('#071426')
  }
}
