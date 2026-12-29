import { UIAbility } from '@kit.AbilityKit';
import { window } from '@kit.ArkUI';
import { DesktopStore } from '../widget/DesktopStore';

export default class EntryAbility extends UIAbility {
  onBackground(): void {
    new DesktopStore(this.context).refreshAll();
  }

  onWindowStageCreate(windowStage: window.WindowStage): void {
    windowStage.loadContent('pages/Index');
  }
}
