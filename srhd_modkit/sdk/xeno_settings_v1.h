#pragma once
#include <windows.h>
#include <cwchar>
#include <cerrno>
#include <cstddef>
#include <utility>
#include <type_traits>

// Optional PE32 export: DWORD WINAPI XenoPlugin_SettingsV1(XenoSettingsV1*).
// Only Query/Set carry an INI key. Never retain pointers or mutate live state
// before Publish. Begin replaces any abandoned draft. Rollback undoes Publish.
struct XenoSettingsV1
{
    enum Operation : DWORD { Query, Begin, Set, Check, Publish, Rollback };
    enum Result : DWORD { Restart=0, Live=1, NextMusic=2 };
    DWORD size=sizeof(XenoSettingsV1);
    Operation op=Query;
    const wchar_t* section=nullptr;
    const wchar_t* key=nullptr;
    const wchar_t* value=nullptr;
    wchar_t reason[128]={};

    // Optional tail. The original V1 request ends immediately before type.
    enum Kind : DWORD { Unspecified, Integer, Switch };
    Kind type=Unspecified;
    int minimum=0, maximum=0;
    // Optional Query metadata, independent of Live/Restart. Older loaders
    // still receive type and bounds when they provide the previous V1 size.
    enum Flag : DWORD { NewGameOnlyFlag=1 };
    DWORD flags=0;
    static bool Valid(const XenoSettingsV1* r) noexcept
    {
        return r && r->size>=offsetof(XenoSettingsV1,type);
    }
    DWORD Describe(int lo,int hi,Result result=Live) noexcept
    {
        if (lo>hi) return Restart;
        if (op==Query && size>=offsetof(XenoSettingsV1,flags))
        {
            type=(lo==0 && hi==1)?Switch:Integer;
            minimum=lo;
            maximum=hi;
        }
        return result;
    }

    bool Is(const wchar_t* group,const wchar_t* name) const noexcept
    {
        return section && key && !_wcsicmp(section,group) && !_wcsicmp(key,name);
    }
    void NewGameOnly(const wchar_t* group,const wchar_t* name) noexcept
    {
        if (op==Query && size>=sizeof(XenoSettingsV1) && Is(group,name))
            flags|=NewGameOnlyFlag;
    }
    DWORD RequireRestart(const wchar_t* why) noexcept
    {
        lstrcpynW(reason,why,128);
        return Restart;
    }
    // Use the same bounds as configGetInt at startup. Unlisted keys restart.
    template<class T> bool Bind(const wchar_t* group,const wchar_t* name,
                                T& draft,int lo,int hi) noexcept
    {
        if (!Is(group,name) || lo>hi) return false;
        if (op==Query) return Describe(lo,hi)==Live;
        if (op!=Set || !value || !*value) return false;
        wchar_t* end=nullptr;
        errno=0;
        long n=std::wcstol(value,&end,10);
        if (errno==ERANGE || !end || *end || n<lo || n>hi) return false;
        draft=static_cast<T>(n);
        return true;
    }
};
using XenoSettingsFnV1=DWORD (WINAPI*)(XenoSettingsV1*);

// Main-thread settings. For background readers, implement a synchronized
// publication step instead. All data owned by a request stays in its DLL.
template<class T> class XenoDraftV1
{
    T pending{};
    enum class Phase { Idle, Editing, Checked, Published };
    Phase phase=Phase::Idle;
public:
    template<class Bind,class Check,class Notify>
    DWORD Run(XenoSettingsV1* r,T& active,Bind bind,Check check,Notify notify) noexcept
    {
        using S=XenoSettingsV1;
        static_assert(std::is_nothrow_copy_assignable_v<T> && std::is_nothrow_swappable_v<T>);
        static_assert(std::is_nothrow_invocable_v<Notify>);
        if (!S::Valid(r)) return S::Restart;
        switch (r->op)
        {
        case S::Query: return bind(*r,pending);
        case S::Begin:
            pending=active;
            phase=Phase::Editing;
            return S::Live;
        case S::Set:
        {
            if (phase!=Phase::Editing) return S::Restart;
            DWORD result=bind(*r,pending);
            if (result!=S::Live && result!=S::NextMusic) phase=Phase::Idle;
            return result;
        }
        case S::Check:
            if (phase!=Phase::Editing) return S::Restart;
            phase=check(pending)?Phase::Checked:Phase::Idle;
            return phase==Phase::Checked?S::Live:S::Restart;
        case S::Publish:
        case S::Rollback:
            if (phase!=(r->op==S::Publish?Phase::Checked:Phase::Published)) return S::Restart;
            std::swap(active,pending);
            phase=r->op==S::Publish?Phase::Published:Phase::Idle;
            notify();
            return S::Live;
        default: return S::Restart;
        }
    }

    template<class Bind> DWORD Run(XenoSettingsV1* r,T& active,Bind bind) noexcept
    {
        return Run(r,active,bind,[](const T&){return true;},[]() noexcept {});
    }
};
