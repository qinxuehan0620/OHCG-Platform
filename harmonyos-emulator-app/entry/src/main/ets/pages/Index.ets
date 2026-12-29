import { webview } from '@kit.ArkWeb';
import { promptAction } from '@kit.ArkUI';
import { fileIo, picker } from '@kit.CoreFileKit';
import { DesktopStore } from '../widget/DesktopStore';

// 首页由 HAP 提供。保留回环地址作为网页源，使联调 API 和本地存储在两种模式下保持一致。
const EDITOR_URL: string = 'http://127.0.0.1:8080/';

@Entry
@Component
struct Index {
  private controller: webview.WebviewController = new webview.WebviewController();
  private downloadDelegate: webview.WebDownloadDelegate = new webview.WebDownloadDelegate();
  private desktopBridge: DesktopStore = new DesktopStore(getContext(this));
  @State loading: boolean = true;
  @State loadError: string = '';

  private async exportDownload(path: string, name: string): Promise<void> {
    try {
      const options = new picker.DocumentSaveOptions();
      options.newFileNames = [name];
      const locations = await new picker.DocumentViewPicker(getContext(this)).save(options);
      if (!locations.length) {
        promptAction.showToast({ message: '已取消保存，可再次点击下载', duration: 3500 });
        return;
      }
      const target = fileIo.openSync(locations[0], fileIo.OpenMode.READ_WRITE);
      try {
        fileIo.copyFileSync(path, target.fd);
      } finally {
        fileIo.closeSync(target);
      }
      promptAction.showToast({ message: '已保存：' + name + '，请在文件管理中查看', duration: 3500 });
      console.info('OHCG download exported: ' + locations[0]);
    } catch (error) {
      console.error('OHCG download export failed: ' + JSON.stringify(error));
      promptAction.showToast({ message: '文件保存失败，请重新下载并选择保存位置', duration: 3500 });
    }
  }

  private attachDownloads(): void {
    try {
      this.downloadDelegate.onBeforeDownload((item: webview.WebDownloadItem) => {
        const name = (item.getSuggestedFileName() || 'OHCG-download.json').replace(/[\\/:*?"<>|]/g, '_');
        const sandboxPath = getContext(this).filesDir + '/' + name;
        console.info('OHCG download before: ' + name);
        promptAction.showToast({ message: '开始下载：' + name, duration: 2000 });
        try {
          item.start(sandboxPath);
          console.info('OHCG download start: ' + sandboxPath);
        } catch (error) {
          item.cancel();
          promptAction.showToast({ message: '无法开始下载，请重试', duration: 3500 });
        }
      });
      this.downloadDelegate.onDownloadFinish((item: webview.WebDownloadItem) => {
        console.info('OHCG download finish: ' + item.getFullPath());
        const name = (item.getSuggestedFileName() || 'OHCG-download.json').replace(/[\\/:*?"<>|]/g, '_');
        this.exportDownload(item.getFullPath(), name);
      });
      this.downloadDelegate.onDownloadFailed((item: webview.WebDownloadItem) => {
        console.error('OHCG download failed: ' + item.getLastErrorCode());
        promptAction.showToast({ message: '下载失败：' + item.getLastErrorCode(), duration: 3500 });
      });
      this.controller.setDownloadDelegate(this.downloadDelegate);
    } catch (e) {
      console.error('OHCG download delegate init failed');
    }
  }

  build() {
    Stack() {
      Web({ src: EDITOR_URL, controller: this.controller })
        .javaScriptAccess(true)
        .domStorageAccess(true)
        .fileAccess(false)
        .javaScriptProxy({ object: this.desktopBridge, name: 'OHCGNative', methodList: ['syncCard', 'listWidgets'], controller: this.controller })
        .onControllerAttached(() => this.attachDownloads())
        .onInterceptRequest((event: OnInterceptRequestEvent) => {
          if (event.request.getRequestUrl() !== EDITOR_URL) {
            return null;
          }
          const response = new WebResourceResponse();
          response.setResponseData($rawfile('workbench.html'));
          response.setResponseEncoding('utf-8');
          response.setResponseMimeType('text/html');
          response.setResponseCode(200);
          response.setReasonMessage('OK');
          response.setResponseHeader([{ headerKey: 'Cache-Control', headerValue: 'no-store' }]);
          return response;
        })
        .width('100%')
        .height('100%')
        .onPageBegin(() => {
          this.loading = true;
          this.loadError = '';
        })
        .onPageEnd(() => {
          this.loading = false;
        })
        .onErrorReceive((event: OnErrorReceiveEvent) => {
          if (!event.request.isMainFrame()) {
            return;
          }
          this.loading = false;
          this.loadError = '无法打开内置编辑器';
        })

      if (this.loading && this.loadError === '') {
        Column({ space: 14 }) {
          LoadingProgress().width(52).height(52).color('#1598d0')
          Text('正在打开 OHCG 一体化平台…').fontSize(16).fontColor('#dbeafe')
        }
        .width('100%')
        .height('100%')
        .justifyContent(FlexAlign.Center)
        .backgroundColor('#071426')
      }

      if (this.loadError !== '') {
        Column({ space: 16 }) {
          Text('OHCG').fontSize(30).fontWeight(FontWeight.Bold).fontColor('#5cd6ff')
          Text(this.loadError).fontSize(18).fontWeight(FontWeight.Medium).fontColor('#ffffff')
          Text('请重新加载。若仍无法打开，请检查安装包是否包含工作台资源。')
            .fontSize(13)
            .fontColor('#8eb6d7')
            .lineHeight(21)
            .textAlign(TextAlign.Center)
          Button('重新加载')
            .backgroundColor('#1598d0')
            .fontColor('#ffffff')
            .onClick(() => {
              this.loadError = '';
              this.loading = true;
              this.controller.refresh();
            })
        }
        .width('100%')
        .height('100%')
        .padding(28)
        .justifyContent(FlexAlign.Center)
        .backgroundColor('#071426')
      }
    }
    .width('100%')
    .height('100%')
    .backgroundColor('#071426')
  }
}
