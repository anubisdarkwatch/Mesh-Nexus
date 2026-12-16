const {chromium}=require('playwright'), assert=require('node:assert/strict');
(async()=>{
const browser=await chromium.launch({executablePath:process.env.CHROME || undefined});
try{
 const url='http://127.0.0.1:8765/', errors=[];
 const page=await browser.newPage({viewport:{width:1366,height:768}});
 page.on('pageerror',e=>errors.push(e.message));
 const modal=page.locator('#nxIntro');
 await page.goto(url);
 assert(await modal.isVisible());
 await page.waitForTimeout(1380);
 if(process.env.SHOTS)await page.screenshot({path:'/tmp/wide.png'});
 await modal.waitFor({state:'hidden',timeout:3500});
 assert(await page.locator('header').isVisible());
 await page.locator('[data-page="appearance"]').click();
 await page.click('#nxReplay');
 assert(await modal.isVisible());
 await page.keyboard.press('Escape');assert(!await modal.isVisible());
 await page.click('#nxReplay');await page.click('#nxSkip');assert(!await modal.isVisible());
 await page.uncheck('#nxAuto');await page.reload();assert(!await modal.isVisible());
 await page.locator('[data-page="appearance"]').click();
 await page.check('#nxAuto');
 await page.setViewportSize({width:390,height:844});
 await page.reload(); assert(await modal.isVisible());
 await page.waitForTimeout(1500);
 if(process.env.SHOTS)await page.screenshot({path:'/tmp/phone.png'});
 await page.click('#nxSkip');
 await page.emulateMedia({reducedMotion:'reduce'});await page.reload();assert(!await modal.isVisible());
 await page.click('[data-page="appearance"]');assert(await page.isDisabled('#nxReplay'));
 await page.emulateMedia({reducedMotion:'no-preference'});
 await page.click('#nxReplay');assert(await modal.isVisible());await page.keyboard.press('Enter');assert(!await modal.isVisible());
 assert.deepEqual(errors,[]);console.log('Intro checks passed');
}finally{await browser.close()}
})().catch(err=>{console.error(err);process.exitCode=1});
