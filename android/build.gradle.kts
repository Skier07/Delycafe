allprojects {
    repositories {
        google()
        mavenCentral()
        if (providers.gradleProperty("rustorePushProject").orNull?.isNotBlank() == true) {
            maven("https://nexus-external.vkteam.ru/repository/maven/") {
                content {
                    includeGroupByRegex("ru[.]rustore[.].*")
                    includeGroupByRegex("com[.]vk[.].*")
                }
            }
        }
    }
}

val newBuildDir: Directory =
    rootProject.layout.buildDirectory
        .dir("../../build")
        .get()
rootProject.layout.buildDirectory.value(newBuildDir)

subprojects {
    val newSubprojectBuildDir: Directory = newBuildDir.dir(project.name)
    project.layout.buildDirectory.value(newSubprojectBuildDir)
}
subprojects {
    project.evaluationDependsOn(":app")
}

tasks.register<Delete>("clean") {
    delete(rootProject.layout.buildDirectory)
}
