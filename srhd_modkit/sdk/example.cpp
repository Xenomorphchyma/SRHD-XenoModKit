// MSVC x86. Add XenoPlugin_SettingsV1=_XenoPlugin_SettingsV1@4 to EXPORTS.
#define WIN32_LEAN_AND_MEAN
#include "xeno_settings_v1.h"
#include <utility>

struct Rules { int chance=10; int delay=5; };
// Populate at startup from the INI. Read these values on the game thread.
// Background workers require synchronization.
static Rules current;

extern "C" DWORD WINAPI XenoPlugin_SettingsV1(XenoSettingsV1* r)
{
    using S=XenoSettingsV1;
    static XenoDraftV1<Rules> draft;
    return draft.Run(r,current,[](S& request,Rules& pending) -> DWORD {
        if (request.Is(L"General",L"InstallHooks"))
        {
            request.Describe(0,1,S::Restart);
            return request.RequireRestart(L"Мод подключает обработчики при запуске игры.");
        }
        if (request.Bind(L"Rules",L"Chance",pending.chance,0,100) ||
            request.Bind(L"Rules",L"Delay",pending.delay,1,300))
            return S::Live;
        return S::Restart;
    });
}

#ifdef XENO_SETTINGS_TEST
#include <cassert>
int main()
{
    using S=XenoSettingsV1;
    S r;
    auto run=[&](S::Operation op) { r.op=op;return XenoPlugin_SettingsV1(&r); };
    current.chance=56;
    assert(run(S::Publish)==S::Restart && run(S::Rollback)==S::Restart && current.chance==56);
    assert(run(S::Check)==S::Restart && run(S::Set)==S::Restart);
    assert(run(S::Begin)==S::Live && run(S::Publish)==S::Restart);
    current.chance=10;
    r.size=offsetof(S,type);
    r.section=L"Rules";r.key=L"Delay";
    assert(run(S::Query)==S::Live && r.type==S::Unspecified);
    r.size=sizeof(S);
    assert(run(S::Query)==S::Live && r.type==S::Integer && r.minimum==1 && r.maximum==300);
    r.section=L"General";r.key=L"InstallHooks";
    assert(run(S::Query)==S::Restart && r.reason[0]);
    r.section=L"Rules";r.key=L"Chance";r.value=L"60";
    assert(run(S::Query)==S::Live && current.chance==10);
    assert(run(S::Begin)==S::Live && run(S::Set)==S::Live);
    assert(run(S::Check)==S::Live && current.chance==10);
    assert(run(S::Publish)==S::Live && current.chance==60);
    assert(run(S::Rollback)==S::Live && current.chance==10);
    assert(run(S::Rollback)==S::Restart && run(S::Publish)==S::Restart);
    assert(run(S::Begin)==S::Live);
    r.value=L"101";assert(run(S::Set)==S::Restart);
    assert(run(S::Check)==S::Restart && run(S::Publish)==S::Restart && current.chance==10);
    assert(run(S::Begin)==S::Live);
    auto refuse=[](const Rules&){return false;};
    XenoDraftV1<Rules> invalid;
    r.op=S::Begin;
    auto rejected=[&](){return invalid.Run(&r,current,[](S&,Rules&){return S::Live;},refuse,[]() noexcept {});};
    assert(rejected()==S::Live);
    r.op=S::Check;assert(rejected()==S::Restart);
    r.op=S::Publish;assert(rejected()==S::Restart);
    r.key=L"Unknown";assert(run(S::Query)==S::Restart);
}
#endif
