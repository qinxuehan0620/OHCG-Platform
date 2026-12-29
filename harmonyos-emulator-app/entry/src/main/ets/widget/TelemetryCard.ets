import { DisplayItem, DisplayCard, WidgetConfig, renderDesktop } from './DesktopModel';

const storage = new LocalStorage();

@Entry(storage)
@Component
struct TelemetryCard {
  @LocalStorageProp('source') @Watch('sample') source: string = '';
  @LocalStorageProp('number') number: number = 0;
  @LocalStorageProp('total') total: number = 0;
  @LocalStorageProp('position') cardPosition: number = 0;
  @LocalStorageProp('sampledAt') @Watch('sample') sampledAt: number = 0;
  @State view: DisplayCard = new DisplayCard();

  aboutToAppear(): void {
    this.sample();
  }

  // TextClock reports visible minute changes on cards. Generate a local sample
  // without contacting the workbench or starting a background service.
  sample(): void {
    if (this.source) {
      const config = JSON.parse(this.source) as WidgetConfig;
      this.view = renderDesktop(config, Date.now());
    } else {
      this.view = new DisplayCard();
    }
  }

  @Builder
  tile(item: DisplayItem) {
    Column({ space: 1 }) {
      Text(item.name)
        .fontSize(11).minFontSize(7).maxFontSize(item.compact ? 9 : 11).fontColor('#334866')
        .fontWeight(FontWeight.Medium).maxLines(1).textOverflow({ overflow: TextOverflow.Ellipsis })
      if (item.type === 'alarmLamp') {
        Text('● ' + item.status).fontColor(item.color).fontSize(11)
          .minFontSize(7).maxFontSize(item.compact ? 9 : 11).maxLines(1)
          .width('100%').textAlign(TextAlign.Center)
      } else {
        if (item.type === 'timelineCurve' && !item.compact) {
          Polyline().points(item.points).height(10).width(item.plotWidth).strokeWidth(1.6)
            .fill(Color.Transparent).stroke(item.color)
        } else if (!item.compact && (item.type === 'gaugeDashboard' || item.type === 'alarmBar')) {
          Progress({ value: item.percent, total: 100, type: ProgressType.Linear })
            .color(item.color).width('86%').height(4)
        } else if (item.type === 'commandButton' && !item.compact) {
          Text('指令预览').fontColor('#50627C').fontSize(9)
        }
        Text(item.value).fontColor(item.color).fontSize(15).fontWeight(FontWeight.Bold)
          .minFontSize(7).maxFontSize(item.compact ? 10 : 15).maxLines(1)
      }
    }
    .justifyContent(FlexAlign.Center)
    .width(item.w).height(item.h)
    .position({ x: item.x, y: item.y })
    .padding({ left: 2, right: 2 })
    .backgroundColor(item.background).borderRadius(8).clip(true)
  }

  build() {
    Column({ space: 2 }) {
      Row({ space: 4 }) {
        Text(this.number.toString()).fontSize(10).fontColor('#2358BA')
          .padding({ left: 4, right: 4, top: 1, bottom: 1 }).backgroundColor('#E5EFFF').borderRadius(4)
        Text(this.view.title).fontSize(13).fontWeight(FontWeight.Bold).fontColor('#162944')
          .minFontSize(9).maxFontSize(13).maxLines(1)
          .textOverflow({ overflow: TextOverflow.Ellipsis }).layoutWeight(1)
        if (this.total > 1) {
          Text('换卡 ' + this.cardPosition + '/' + this.total)
            .fontSize(10).fontColor('#2358BA').fontWeight(FontWeight.Medium)
            .padding({ left: 4, right: 4, top: 3, bottom: 3 })
            .backgroundColor('#E5EFFF').borderRadius(5)
            .onClick(() => {
              postCardAction(this, { action: 'message', params: { mode: 'next' } });
            })
        }
      }.width('94%')
      if (this.view.items.length > 0) {
        Stack({ alignContent: Alignment.TopStart }) {
          ForEach(this.view.items, (item: DisplayItem) => {
            this.tile(item)
          })
        }.width('100%').layoutWeight(1)
          .onClick(() => {
            postCardAction(this, { action: 'message', params: { mode: 'refresh' } });
          })
        Row({ space: 3 }) {
          Text('模拟').fontSize(9).fontColor('#50627C')
          TextClock().format('HH:mm').fontSize(9).fontColor('#50627C')
            .onDateChange(() => { this.sample(); })
          Text('· 点击刷新').fontSize(9).fontColor('#50627C')
          Text('v' + this.view.version).fontSize(9).fontColor('#50627C')
        }.onClick(() => {
          postCardAction(this, { action: 'message', params: { mode: 'refresh' } });
        })
      } else {
        Text(this.source ? '当前卡片暂无组件' : '打开工作台，选择卡片并点“同步到桌面”')
          .fontSize(12).fontColor('#50627C').textAlign(TextAlign.Center).layoutWeight(1)
          .onClick(() => {
            postCardAction(this, { action: 'message', params: { mode: 'refresh' } });
          })
      }
    }
    .width('100%').height('100%').padding(8).backgroundColor('#FFFFFF')
  }
}
