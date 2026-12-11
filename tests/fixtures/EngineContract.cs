// TEST DOUBLE ONLY. These signatures let the real mod source run in a synthetic
// process. Passing this fixture is NOT evidence that the game API is compatible.
using System;
using System.Collections.Generic;
using System.Threading;

namespace Sims3.SimIFace
{
    [AttributeUsage(AttributeTargets.All)] public sealed class TunableAttribute : Attribute { }
    public struct Vector3
    {
        public float x, y, z;
        public Vector3(float a, float b, float c) { x = a; y = b; z = c; }
    }
    public struct ObjectGuid
    {
        public ulong Value;
        public ObjectGuid(ulong value) { Value = value; }
        public T ObjectFromId<T>() where T : class { ulong id=Value; return Sims3.Gameplay.Queries.All.Find(o => o.ObjectId.Value == id) as T; }
    }
    public struct ResourceKey
    {
        public ulong InstanceId; public uint TypeId, GroupId;
        public ResourceKey(ulong i, uint t, uint g) { InstanceId = i; TypeId = t; GroupId = g; }
        public override string ToString() { return "SYNTHETIC_RESOURCE"; }
    }
    public struct DateAndTime { public long Ticks; public DateAndTime(long ticks) { Ticks=ticks; } }
    public static class Gameflow { public enum GameSpeed { Pause, Normal, Double, Triple } }
    public class LoadSaveFileInfo : IDisposable { public string ID; public void Dispose() { } }
    public static class LoadSaveManager
    {
        public static LoadSaveFileInfo CreateLoadSaveFileInfo(string name) { return new LoadSaveFileInfo { ID = name }; }
        public static uint SaveGame(LoadSaveFileInfo info, bool travel) { return 0; }
    }
    public static class World { public static event EventHandler OnWorldLoadFinishedEventHandler; }
    public static class StopWatch { public enum TickStyles { Seconds } }
    public static class Simulator
    {
        public static Queue<Sims3.Gameplay.Utilities.OneShotFunctionTask> Tasks = new Queue<Sims3.Gameplay.Utilities.OneShotFunctionTask>();
        public static void AddObject(object task) { Tasks.Enqueue((Sims3.Gameplay.Utilities.OneShotFunctionTask)task); }
    }
}
namespace Sims3.Gameplay.Utilities
{
    public static class SimClock { public static long CurrentTicks = 1000; public static Sims3.SimIFace.DateAndTime StartTime; }
    public delegate void Function();
    public class OneShotFunctionTask
    {
        public Function Action;
        public OneShotFunctionTask(Function action, Sims3.SimIFace.StopWatch.TickStyles style, float delay) { Action = action; }
    }
}
namespace Sims3.Gameplay.CAS
{
    public class Household
    {
        public static Household ActiveHousehold;
        public static List<Household> sHouseholdList = new List<Household>();
        public ulong HouseholdId;
        public int FamilyFunds;
        public string Name;
        public Sims3.Gameplay.Core.Lot LotHome;
        public void ModifyFamilyFunds(int delta) { FamilyFunds += delta; }
    }
    public class SimDescription
    {
        public static Dictionary<ulong, SimDescription> All = new Dictionary<ulong, SimDescription>();
        public ulong SimDescriptionId;
        public Sims3.Gameplay.CAS.Household Household;
        public Sims3.Gameplay.Actors.Sim CreatedSim;
        public static SimDescription Find(ulong id) { return All.ContainsKey(id) ? All[id] : null; }
    }
}
namespace Sims3.Gameplay.Core
{
    public class Lot : Sims3.Gameplay.Abstracts.GameObject { public ulong LotId; }
    public class Terrain : Sims3.Gameplay.Abstracts.GameObject
    {
        public static Terrain Singleton = new Terrain();
        public class GoHere : Sims3.Gameplay.Interactions.InteractionInstance
        {
            private Sims3.SimIFace.Vector3 mDestination;
            public static Sims3.Gameplay.Interactions.InteractionDefinition GetSingleton(Sims3.Gameplay.Actors.Sim sim, Sims3.SimIFace.Vector3 pos)
            { return new RouteDefinition(); }
            public void SetDestination(Sims3.SimIFace.Vector3 pos, bool flag) { mDestination = pos; }
        }
        public class RouteDefinition : Sims3.Gameplay.Interactions.InteractionDefinition
        {
            public override Sims3.Gameplay.Interactions.InteractionInstance CreateInstance(Sims3.Gameplay.Abstracts.GameObject target, Sims3.Gameplay.Actors.Sim actor, Sims3.Gameplay.Autonomy.InteractionPriority priority, bool a, bool b)
            { return new GoHere { Id = Next(), InteractionDefinition = this, InstanceActor=actor, Target=target, mFlags=b ? 0x40 : 0 }; }
        }
    }
    public static class LotManager { public static List<Sims3.Gameplay.Actors.Sim> Actors = new List<Sims3.Gameplay.Actors.Sim>(); }
}
namespace Sims3.Gameplay.Actors
{
    public class AutonomyDouble
    {
        public int Disabled;
        public void IncrementAutonomyDisabled() { Disabled++; }
        public void DecrementAutonomyDisabled() { Disabled--; }
    }
    public class MotivesDouble { public float GetValue(Sims3.Gameplay.ActorSystems.CommodityKind kind) { return 20; } public void SetValue(Sims3.Gameplay.ActorSystems.CommodityKind kind, float value) { } }
    public class Sim : Sims3.Gameplay.Abstracts.GameObject
    {
        public Sims3.Gameplay.CAS.SimDescription SimDescription;
        public Sims3.Gameplay.CAS.Household Household;
        public Sims3.Gameplay.Interactions.InteractionInstance CurrentInteraction;
        public MotivesDouble Motives = new MotivesDouble();
        public AutonomyDouble Autonomy = new AutonomyDouble();
        public Sims3.Gameplay.ActorSystems.InteractionQueue InteractionQueue = new Sims3.Gameplay.ActorSystems.InteractionQueue();
    }
}

namespace Sims3.Gameplay.Abstracts
{
    public class GameObject
    {
        public Sims3.SimIFace.ObjectGuid ObjectId;
        public Sims3.SimIFace.Vector3 Position;
        public Sims3.SimIFace.Vector3 ForwardVector=new Sims3.SimIFace.Vector3(0,0,1);
        public Sims3.Gameplay.Core.Lot LotCurrent;
        public bool HasBeenDestroyed, Charred, InInventory;
        public bool IsOn { get; set; }
        public Sims3.SimIFace.ResourceKey Resource = new Sims3.SimIFace.ResourceKey(1,2,3);
        public void SetPosition(Sims3.SimIFace.Vector3 position) { Position = position; }
        public void SetForward(Sims3.SimIFace.Vector3 value) { ForwardVector = value; }
        public void Destroy() { HasBeenDestroyed=true; Sims3.Gameplay.Queries.All.Remove(this); }
        public Sims3.SimIFace.ResourceKey GetResourceKey() { return Resource; }
        public List<Sims3.Gameplay.Interactions.InteractionObjectPair> GetAllInteractionsForActor(Sims3.Gameplay.Actors.Sim actor)
        { return new List<Sims3.Gameplay.Interactions.InteractionObjectPair>(); }
        public List<Sims3.Gameplay.Interactions.InteractionObjectPair> GetAllInventoryInteractionsForActor(Sims3.Gameplay.Actors.Sim actor)
        { return GetAllInteractionsForActor(actor); }
    }
}
namespace Sims3.Gameplay.Autonomy
{
    public class Autonomy { public int Updates; public void Update() { Updates++; } }
    public enum InteractionPriorityLevel { UserDirected }
    public class InteractionPriority { public InteractionPriority(InteractionPriorityLevel level) { } }
}
namespace Sims3.Gameplay.ActorSystems
{
    public enum CommodityKind { Hunger, Energy, Bladder, Social, Hygiene, Fun }
    public class InteractionQueue
    {
        public List<Sims3.Gameplay.Interactions.InteractionInstance> InteractionList = new List<Sims3.Gameplay.Interactions.InteractionInstance>();
        public void CancelAllInteractions() { InteractionList.Clear(); }
        public bool Add(Sims3.Gameplay.Interactions.InteractionInstance interaction) { return InsertInteraction(interaction, InteractionList.Count); }
        private bool InsertInteraction(Sims3.Gameplay.Interactions.InteractionInstance interaction, int index) { InteractionList.Insert(index, interaction); return true; }
        public void CancelInteraction(Sims3.Gameplay.Interactions.InteractionInstance interaction, bool flag) { InteractionList.Remove(interaction); }
    }
}
namespace Sims3.Gameplay.Interactions
{
    public class InteractionInstance { public ulong Id; public InteractionDefinition InteractionDefinition; public object InstanceActor; public Sims3.Gameplay.Abstracts.GameObject Target; public int mFlags; }
    public class InteractionObjectPair { public InteractionDefinition InteractionDefinition; }
    public class InteractionDefinition
    {
        private static ulong sNext;
        protected static ulong Next() { return ++sNext; }
        public virtual InteractionInstance CreateInstance(Sims3.Gameplay.Abstracts.GameObject target, Sims3.Gameplay.Actors.Sim actor, Sims3.Gameplay.Autonomy.InteractionPriority priority, bool a, bool b)
        { return new InteractionInstance { Id = Next(), InteractionDefinition = this, InstanceActor=actor, Target=target, mFlags=b ? 0x40 : 0 }; }
    }
}
namespace Sims3.Gameplay
{
    public static class Gameflow
    {
        public enum SetGameSpeedContext { GameStates }
        public static Sims3.SimIFace.Gameflow.GameSpeed CurrentGameSpeed;
        public static void SetGameSpeed(Sims3.SimIFace.Gameflow.GameSpeed speed, SetGameSpeedContext context) { CurrentGameSpeed = speed; }
    }
    public static class GameStates { public static bool HasTravelData; public static string MovingWorldName; }
    public static class Queries
    {
        public static List<Sims3.Gameplay.Abstracts.GameObject> All = new List<Sims3.Gameplay.Abstracts.GameObject>();
        public static T[] GetObjects<T>() where T : class { return All.FindAll(o => o is T).ConvertAll(o => o as T).ToArray(); }
    }
    public static class GlobalFunctions
    {
        public static object CreateObjectOutOfWorld(Sims3.SimIFace.ResourceKey key)
        { var obj=new Sims3.Gameplay.Abstracts.GameObject { Resource=key, ObjectId=new Sims3.SimIFace.ObjectGuid((ulong)(10000+Queries.All.Count)) }; Queries.All.Add(obj); return obj; }
    }
}
namespace Sims3.UI
{
    public class OptionsDouble { public bool CanSaveGame() { return true; } }
    public class Responder
    {
        public static Responder Instance = new Responder();
        public OptionsDouble OptionsModel = new OptionsDouble();
    }
}

internal static class SyntheticGame
{
    private static void Main(string[] args)
    {
        if (args.Length > 0 && args[0] == "gate-selftest")
        {
            Type gate=typeof(SyntheticGame).Assembly.GetType("Sims3Coop.Injected.AuthorityGate");
            var queue=new Sims3.Gameplay.ActorSystems.InteractionQueue();
            var entry=new Sims3.Gameplay.Interactions.InteractionInstance();
            if (!queue.Add(entry)) throw new Exception("Default gate changed stock behavior");
            gate.GetField("Queue").SetValue(null,new Predicate<object>(o => false));
            if (queue.Add(entry) || queue.InteractionList.Count != 1) throw new Exception("Queue gate failed");
            var household=new Sims3.Gameplay.CAS.Household { FamilyFunds=100 };
            gate.GetField("Funds").SetValue(null,new Predicate<object>(o => false));
            household.ModifyFamilyFunds(50);
            if (household.FamilyFunds != 100) throw new Exception("Funds gate failed");
            var autonomy=new Sims3.Gameplay.Autonomy.Autonomy();
            gate.GetField("Heartbeat").SetValue(null,new Predicate<object>(o => false));
            autonomy.Update();
            if (autonomy.Updates != 0) throw new Exception("Heartbeat gate failed");
            gate.GetField("Speed").SetValue(null,new Predicate<object>(o => false));
            Sims3.Gameplay.Gameflow.SetGameSpeed(Sims3.SimIFace.Gameflow.GameSpeed.Triple,Sims3.Gameplay.Gameflow.SetGameSpeedContext.GameStates);
            if(Sims3.Gameplay.Gameflow.CurrentGameSpeed != Sims3.SimIFace.Gameflow.GameSpeed.Pause) throw new Exception("Speed gate failed");
            Console.WriteLine("GATE:ok"); return;
        }
        bool second = args.Length > 0 && args[0] == "two";
        var own = new Sims3.Gameplay.CAS.Household { HouseholdId = second ? 202UL : 101UL, FamilyFunds = second ? 17000 : 16000, Name = "FixtureOwn" };
        var remote = new Sims3.Gameplay.CAS.Household { HouseholdId = second ? 101UL : 202UL, FamilyFunds = second ? 16000 : 17000, Name = "FixtureRemote" };
        Sims3.Gameplay.CAS.Household.ActiveHousehold = own;
        Sims3.Gameplay.CAS.Household.sHouseholdList.Add(own);
        Sims3.Gameplay.CAS.Household.sHouseholdList.Add(remote);
        var one = MakeSim(second ? 2001UL : 1001UL, own, second ? 999UL : 11UL);
        var two = MakeSim(second ? 1001UL : 2001UL, remote, second ? 11UL : 999UL);
        own.LotHome=one.LotCurrent; remote.LotHome=two.LotCurrent;
        var lamp=new Sims3.Gameplay.Abstracts.GameObject { ObjectId=new Sims3.SimIFace.ObjectGuid(second ? 9002UL : 9001UL),
            LotCurrent=second ? own.LotHome : remote.LotHome, Position=new Sims3.SimIFace.Vector3(2501,0,500), IsOn=true };
        Sims3.Gameplay.Queries.All.Add(lamp);
        var input=new Queue<string>();
        var reader=new Thread(() => { string line; while ((line=Console.ReadLine()) != null) lock(input) input.Enqueue(line); });
        reader.IsBackground=true; reader.Start();
        if (second) one.SetPosition(new Sims3.SimIFace.Vector3(2500, 0, 500));
        Sims3Coop.Coop.OnWorldLoaded(null, EventArgs.Empty);
        for (int tick = 0; tick < 240; tick++)
        {
            Thread.Sleep(250);
            lock(input) while(input.Count > 0)
            {
                string command=input.Dequeue();
                if(command=="click-route")
                {
                    var definition=Sims3.Gameplay.Core.Terrain.GoHere.GetSingleton(one,new Sims3.SimIFace.Vector3(4500,0,700));
                    var entry=(Sims3.Gameplay.Core.Terrain.GoHere)definition.CreateInstance(Sims3.Gameplay.Core.Terrain.Singleton,one,new Sims3.Gameplay.Autonomy.InteractionPriority(Sims3.Gameplay.Autonomy.InteractionPriorityLevel.UserDirected),false,true);
                    entry.SetDestination(new Sims3.SimIFace.Vector3(4500,0,700),false); one.InteractionQueue.Add(entry);
                }
                if(command=="visual")
                {
                    var proxy=Sims3.SimIFace.SacsProxy.Current;
                    uint driver=proxy.AcquireDriver(false,one.ObjectId,new Sims3.SimIFace.ResourceKey(77,88,0),1);
                    proxy.SetActor(driver,7,one.ObjectId); proxy.SetParam(driver,8,"test"); proxy.EnterState(driver,7,9);
                    Sims3.SimIFace.Animation.Current.PlayAnimation(one.ObjectId,0,new Sims3.SimIFace.ResourceKey(99,88,0),1,false);
                }
                if(command=="lamp-off") lamp.IsOn=false;
                if(command=="speed-normal") Sims3.Gameplay.Gameflow.SetGameSpeed(Sims3.SimIFace.Gameflow.GameSpeed.Normal,Sims3.Gameplay.Gameflow.SetGameSpeedContext.GameStates);
                if(command=="lamp-delete") lamp.Destroy();
                if(command=="lamp-new")
                {
                    lamp=new Sims3.Gameplay.Abstracts.GameObject { Resource=new Sims3.SimIFace.ResourceKey(1,2,3), ObjectId=new Sims3.SimIFace.ObjectGuid(9999), LotCurrent=second ? own.LotHome : remote.LotHome, Position=new Sims3.SimIFace.Vector3(2510,0,501), IsOn=true };
                    Sims3.Gameplay.Queries.All.Add(lamp);
                }
            }
            if (Sims3.SimIFace.Simulator.Tasks.Count > 0) Sims3.SimIFace.Simulator.Tasks.Dequeue().Action();
            Console.WriteLine("REPORT|" + two.Position.x.ToString(System.Globalization.CultureInfo.InvariantCulture) + "|" +
                remote.FamilyFunds + "|" + two.Autonomy.Disabled);
            Console.WriteLine("DETAIL|"+one.InteractionQueue.InteractionList.Count+"|"+lamp.Position.x.ToString(System.Globalization.CultureInfo.InvariantCulture)+"|"+lamp.IsOn+"|"+Sims3.SimIFace.Animation.Calls+"|"+Sims3.SimIFace.SacsProxy.Calls);
        }
        GC.KeepAlive(one);
    }

    private static Sims3.Gameplay.Actors.Sim MakeSim(ulong id, Sims3.Gameplay.CAS.Household household, ulong lot)
    {
        var desc = new Sims3.Gameplay.CAS.SimDescription { SimDescriptionId = id, Household = household };
        var sim = new Sims3.Gameplay.Actors.Sim { SimDescription = desc, Household = household,
            LotCurrent = new Sims3.Gameplay.Core.Lot { LotId = lot }, Position = new Sims3.SimIFace.Vector3(10, 0, 20) };
        desc.CreatedSim = sim;
        Sims3.Gameplay.CAS.SimDescription.All.Add(id, desc);
        Sims3.Gameplay.Core.LotManager.Actors.Add(sim);
        sim.ObjectId=new Sims3.SimIFace.ObjectGuid(id+500);
        Sims3.Gameplay.Queries.All.Add(sim);
        return sim;
    }
}

namespace Sims3.SimIFace
{
    public interface IAnimation
    {
        void PlayAnimation(ObjectGuid id,uint track,ResourceKey clip,float scale,bool yield);
        void StopAllAnimation(ObjectGuid id);
    }
    public static class Animation
    {
        private static IAnimation Instance=new AnimationImplementation();
        public static IAnimation Current { get { return Instance; } }
        public static int Calls;
        private class AnimationImplementation : IAnimation
        {
            public void PlayAnimation(ObjectGuid id,uint track,ResourceKey clip,float scale,bool yield) { Calls++; }
            public void StopAllAnimation(ObjectGuid id) { Calls++; }
        }
    }
    public interface ISacsProxy
    {
        uint AcquireDriver(bool allowYield,ObjectGuid host,ResourceKey key,int priority);
        void ReleaseDriver(uint driver);
        void SetActor(uint driver,uint actor,ObjectGuid obj);
        void SetParam(uint driver,uint key,string value);
        void EnterState(uint driver,uint actor,uint state);
    }
    public static class SacsProxy
    {
        private static ISacsProxy gSacsProxy=new SacsImplementation();
        public static ISacsProxy Current { get { return gSacsProxy; } }
        public static int Calls;
        private class SacsImplementation : ISacsProxy
        {
            private uint next;
            public uint AcquireDriver(bool allowYield,ObjectGuid host,ResourceKey key,int priority) { Calls++; return ++next; }
            public void ReleaseDriver(uint driver) { Calls++; }
            public void SetActor(uint driver,uint actor,ObjectGuid obj) { Calls++; }
            public void SetParam(uint driver,uint key,string value) { Calls++; }
            public void EnterState(uint driver,uint actor,uint state) { Calls++; }
        }
    }
}
