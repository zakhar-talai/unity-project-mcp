namespace Sample.Installers
{
    [System.Serializable] public class AudioInstaller : IInstaller { public void Install() {} }
    [System.Serializable] public class ShopInstaller : IInstaller { public void Install() {} }
    [System.Serializable] public class OrphanInstaller : IInstaller { public void Install() {} }
    public abstract class BaseInstaller : IInstaller { public abstract void Install(); }
}
